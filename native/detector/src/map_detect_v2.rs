//! Detekcja 2.0: kandydaci map SADZENI PARAMI OSI z bitów (map_grid), zamiast
//! sztywnej listy kształtów vendorowych z map_detect.rs.
//!
//! Przewagi nad v1 (wnioski z baseline'u 10 realnych plików, 2026-07-02):
//! wymiary wynikają z realnych długości osi (koniec przyciągania 11x14 do
//! najbliższego kształtu z listy i osi Y off-by-few słów), osie malejące
//! (Denso) są legalne, word_size tabeli rozstrzyga treść (u8/u16/u32/float32
//! przez znormalizowaną niegładkość), a adresy osi są zakotwiczone w binarce.
//!
//! Dwa tory kandydatów:
//! - GLUE: układ przyklejony [oś][oś][dane] (EDC17 potwierdzony EXACT jako
//!   [Y][X], oba przypisania próbowane — treść tabeli rozstrzyga),
//! - ŁAŃCUCH (POINTER-lite): za mapą GLUE kolejne siatki o tym samym stride
//!   to mapy-siostry bez własnych osi; osie dobierane z PULI (axis_pool,
//!   pewność heurystyczna w axis_confidence — nigdy "twarda").
//!
//! Znane ograniczenie: pula osi o RÓWNYCH długościach ułożonych ciągiem
//! dekoduje się jak gładka mapa (sawtooth o okresie cols) — treścią
//! nierozróżnialne; dorżnie to dopiero parser deskryptorów POINTER.

use crate::axis_pool::{
    coalesce_regions, detect_flash_base, find_pointer_tables, pointer_targets, AxisPool,
};
use crate::map_detect::InspectMapCandidate;
use crate::map_grid::{
    decode_block, find_axis_runs, grid_incoherence, is_smooth_axis, AxisRun, GridEndian,
};
use crate::map_profiles;

/// Minimalna/maksymalna długość osi w słowach. Dolna granica 4 dopuszcza małe
/// mapy (4x4 bywa np. przy regeneracji DPF); przed FP broni walidacja tabeli.
const MIN_AXIS_LEN: usize = 4;
const MAX_AXIS_LEN: usize = 35;
/// Krok osi może odchylić się do 4x średniej.
const REGULAR_FACTOR: f64 = 4.0;
/// Ile końcowych słów runu X mogło już należeć do gładkiego wiersza tabeli.
const MAX_ABSORBED_WORDS: usize = 2;
/// Twardy sufit niegładkości tabeli i punkt zerowy jej oceny (kalibracja na
/// baseline 10 plików przed promocją — synt. gładkie mapy ~0.07, szum ~2.0).
const MAX_INCOHERENCE: f64 = 0.5;
const MIN_SCORE: f32 = 0.6;
/// Ile map-sióstr maksymalnie doklejamy za jednym zalążkiem GLUE.
const MAX_CHAIN: usize = 8;
/// Normalizacja punktacji puli (~max: 1.0 długość + 0.5 zakres + 1.0
/// lokalność + 0.2 pointer) do axis_confidence [0,1].
const POOL_CONF_NORM: f32 = 2.7;
/// Kwantyzacja float→i64 dla metryk siatki (zakres mapowany na [0, 1e6]).
const F32_QUANT_STEPS: f64 = 1e6;

fn fmt_hex(width: usize, value: u32) -> String {
    format!("{:0width$X}", value, width = width)
}

/// Gradacja jakości osi jak axis_score z v1, ale bez założenia kierunku —
/// malejące osie (Denso) oceniane symetrycznie do rosnących.
fn axis_quality(values: &[i64]) -> f32 {
    if values.len() < 3 {
        return 0.0;
    }
    let diffs: Vec<i64> = values.windows(2).map(|w| w[1] - w[0]).collect();
    let pos = diffs.iter().filter(|&&d| d > 0).count();
    let neg = diffs.iter().filter(|&&d| d < 0).count();
    let mono = pos.max(neg) as f32 / diffs.len() as f32;
    let uniq = diffs.iter().filter(|&&d| d != 0).count() as f32 / diffs.len() as f32;
    let non_zero = values.iter().filter(|&&v| v != 0).count() as f32 / values.len() as f32;
    let min = values.iter().min().copied().unwrap_or(0);
    let max = values.iter().max().copied().unwrap_or(0);
    let range = if max > min { 1.0 } else { 0.0 };
    0.45 * mono + 0.25 * uniq + 0.20 * non_zero + 0.10 * range
}

struct TableFit {
    elem: u8,
    is_float: bool,
    incoherence: f64,
    /// Frakcja wierszy o niestałej treści — tabela zdominowana fillerem ma
    /// znikomą niegładkość (diff 0), więc sama metryka jej nie odrzuci.
    dynamic_frac: f32,
    min: f64,
    max: f64,
}

impl TableFit {
    fn table_q(&self) -> f32 {
        (1.0 - (self.incoherence / MAX_INCOHERENCE) as f32) * self.dynamic_frac
    }
}

/// Dekoduje f32 i kwantyzuje do i64 pod metryki siatki (grid_incoherence i
/// is_smooth_axis normalizują przez zakres, więc kwantyzacja jest neutralna).
/// None gdy poza obraz lub wartości nie wyglądają jak kalibracja fizyczna
/// (NaN/inf, |v|>1e9 — u16/u32 czytane jako f32 dają śmieciowe wykładniki).
fn decode_f32_quantized(
    bytes: &[u8],
    off: usize,
    n: usize,
    endian: GridEndian,
) -> Option<(Vec<i64>, f64, f64)> {
    let end = off.checked_add(n.checked_mul(4)?)?;
    if end > bytes.len() {
        return None;
    }
    let mut raw = Vec::with_capacity(n);
    for i in 0..n {
        let p = off + i * 4;
        let arr = [bytes[p], bytes[p + 1], bytes[p + 2], bytes[p + 3]];
        let v = match endian {
            GridEndian::Little => f32::from_le_bytes(arr),
            GridEndian::Big => f32::from_be_bytes(arr),
        } as f64;
        if !v.is_finite() || v.abs() > 1e9 {
            return None;
        }
        raw.push(v);
    }
    let min = raw.iter().copied().fold(f64::INFINITY, f64::min);
    let max = raw.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    // Dane u16/u32 czytane jako f32 lądują w denormalach (~1e-36) i zachowują
    // gładkość (u32 dodatnich floatów ma porządek IEEE) — fizyczna kalibracja
    // nie żyje poniżej mikrojednostek, więc amplituda odcina tę klasę.
    let amax = min.abs().max(max.abs());
    if !(1e-6..=1e9).contains(&amax) {
        return None;
    }
    if !(max - min).is_finite() || max - min < 1e-20 {
        return None;
    }
    let scale = F32_QUANT_STEPS / (max - min);
    let vals = raw
        .iter()
        .map(|&v| ((v - min) * scale).round() as i64)
        .collect();
    Some((vals, min, max))
}

/// Word_size tabeli po treści: minimum znormalizowanej niegładkości po
/// elem 1/2/4 całkowitych i float32 przy endianie osi. Odrzuca tabele stałe
/// (filler) i czyste regularne rampy 1D (to kolejna oś, nie mapa).
fn best_table_fit(
    bytes: &[u8],
    area_end: usize,
    off: usize,
    rows: usize,
    cols: usize,
    endian: GridEndian,
) -> Option<TableFit> {
    fn consider(
        best: &mut Option<TableFit>,
        vals: &[i64],
        rows: usize,
        cols: usize,
        elem: u8,
        is_float: bool,
        min: f64,
        max: f64,
    ) {
        if is_smooth_axis(vals) {
            return;
        }
        let incoherence = grid_incoherence(vals, cols);
        if !incoherence.is_finite() || incoherence > MAX_INCOHERENCE {
            return;
        }
        let dynamic_rows = vals
            .chunks_exact(cols)
            .filter(|row| row.iter().min() != row.iter().max())
            .count();
        if best.as_ref().map_or(true, |b| incoherence < b.incoherence) {
            *best = Some(TableFit {
                elem,
                is_float,
                incoherence,
                dynamic_frac: dynamic_rows as f32 / rows as f32,
                min,
                max,
            });
        }
    }
    let mut best: Option<TableFit> = None;
    // float32 (MD1/MG1) próbowany PRZED u32: prawdziwy float czytany jako u32
    // jest gładki z definicji (porządek IEEE), więc sam inc nie rozstrzyga —
    // a całkowite kalibracje u32 w ECU praktycznie nie występują. Ważny float
    // wyłącza tor u32; nie-float (guard amplitudy) zostawia u32 w grze.
    let mut float_accepted = false;
    if off + rows * cols * 4 <= area_end {
        if let Some((vals, min, max)) = decode_f32_quantized(bytes, off, rows * cols, endian) {
            consider(&mut best, &vals, rows, cols, 4, true, min, max);
            float_accepted = best.as_ref().map_or(false, |b| b.is_float);
        }
    }
    for elem in [1u8, 2, 4] {
        if elem == 4 && float_accepted {
            continue;
        }
        // Bound per elem — inaczej elem=4 wystający poza obszar ubijałby całą
        // hipotezę, mimo że elem=2 przeszedł progi i się mieścił.
        if off + rows * cols * usize::from(elem) > area_end {
            continue;
        }
        let Some(vals) = decode_block(bytes, off, rows * cols, elem, endian) else {
            continue;
        };
        let min = vals.iter().min().copied().unwrap_or(0);
        let max = vals.iter().max().copied().unwrap_or(0);
        if max == min {
            continue;
        }
        consider(
            &mut best, &vals, rows, cols, elem, false, min as f64, max as f64,
        );
    }
    best
}

/// Sygnał granicy mapy przez SZEW, nie ogólną spójność: skok wartości między
/// ostatnim wierszem a wierszem tuż ZA końcem względem typowego kroku
/// kolumnowego wewnątrz mapy. coherence_break karał prawdziwe mapy w
/// "pociągach" (siostra tej samej szerokości za mapą = spójność trwa), a
/// hipotezy przesunięte o wiersz dostawały pełen bonus i wygrywały NMS.
/// Kontynuacja bez skoku = 0.4 (możliwe ucięte rows), skok/koniec obrazu = 1.0.
fn seam_boundary_q(
    bytes: &[u8],
    data_addr: usize,
    rows: usize,
    cols: usize,
    elem: u8,
    is_float: bool,
    endian: GridEndian,
) -> f32 {
    let n = rows * cols;
    // Mapa + wiersz za szwem dekodowane RAZEM: dla float wspólna kwantyzacja
    // (bit-patterny u32 zawyżały internal ~2^31 przy przejściu przez zero i
    // szew nigdy nie odpalał dla map mieszanego znaku — review etapu 2).
    // None = szew poza obrazem/nie-float za mapą = twarda granica.
    let decoded = if is_float {
        decode_f32_quantized(bytes, data_addr, n + cols, endian).map(|(v, _, _)| v)
    } else {
        decode_block(bytes, data_addr, n + cols, elem, endian)
    };
    let Some(vals) = decoded else {
        return 1.0;
    };
    let mut internal = 0.0f64;
    for r in 1..rows {
        for c in 0..cols {
            internal += (vals[r * cols + c] - vals[(r - 1) * cols + c]).abs() as f64;
        }
    }
    internal /= ((rows - 1) * cols) as f64;
    let last = &vals[(rows - 1) * cols..n];
    let after = &vals[n..];
    let seam: f64 = after
        .iter()
        .zip(last)
        .map(|(a, b)| (a - b).abs() as f64)
        .sum::<f64>()
        / cols as f64;
    if seam > 3.0 * (internal + 1.0) {
        1.0
    } else {
        0.4
    }
}

/// Wspólne parametry emisji kandydata (GLUE i łańcuch różnią się startem
/// bloku, adresami osi i pewnością — reszta kontraktu identyczna).
struct CandidateParts<'a> {
    start: usize,
    data_addr: usize,
    rows: usize,
    cols: usize,
    layout: &'static str,
    layout_variant: &'static str,
    fit: &'a TableFit,
    axis_x_addr: usize,
    axis_y_addr: usize,
    axis_confidence: f32,
    boundary_q: f32,
    score: f32,
}

fn build_candidate(
    p: &CandidateParts,
    endian: GridEndian,
    area_idx: usize,
    vendor_hint: Option<&str>,
    axis_labels: &Option<map_profiles::AxisLabels>,
    width: usize,
) -> InspectMapCandidate {
    let start = p.start as u32;
    let end = (p.data_addr + p.rows * p.cols * usize::from(p.fit.elem) - 1) as u32;
    let x_label = axis_labels.as_ref().and_then(|a| a.x_label.clone());
    let y_label = axis_labels.as_ref().and_then(|a| a.y_label.clone());
    InspectMapCandidate {
        start,
        end,
        len: end - start + 1,
        start_hex: fmt_hex(width, start),
        end_hex: fmt_hex(width, end),
        block_start: None,
        block_end: None,
        block_len: None,
        block_start_hex: None,
        block_end_hex: None,
        rows: p.rows as u16,
        cols: p.cols as u16,
        word_size: p.fit.elem,
        endian: endian.label().to_string(),
        layout: p.layout.to_string(),
        score: p.score,
        shape_score: None,
        axis_score: Some(p.axis_confidence),
        table_score: Some(p.fit.table_q()),
        periodic_score: None,
        boundary_score: Some(p.boundary_q),
        layout_variant: Some(p.layout_variant.to_string()),
        table_addr_confidence: Some(p.score),
        vendor_hint: vendor_hint.map(str::to_string),
        data_area_idx: (area_idx + 1) as u32,
        name: Some(format!(
            "Potential map f({},{}) @0x{:X}",
            y_label.as_deref().unwrap_or("Y"),
            x_label.as_deref().unwrap_or("X"),
            p.data_addr
        )),
        axis_x_addr: Some(p.axis_x_addr as u32),
        axis_y_addr: Some(p.axis_y_addr as u32),
        axis_x_len: Some(p.cols as u16),
        axis_y_len: Some(p.rows as u16),
        axis_x_label: x_label,
        axis_y_label: y_label,
        axis_x_scale: None,
        axis_y_scale: None,
        axis_confidence: Some(p.axis_confidence),
        source: Some("map_detect_v2".to_string()),
        source_priority: Some(85),
        description: Some(format!(
            "{} candidate {}x{} | layout {} | endian {} | ws {}{} | incoherence {:.3}",
            if p.layout_variant == "axis_pool_v2" || p.layout_variant == "axis_pool_attach_v2" {
                "Pool-axis"
            } else {
                "Axis-pair"
            },
            p.rows,
            p.cols,
            p.layout,
            endian.label(),
            p.fit.elem,
            if p.fit.is_float { " float32" } else { "" },
            p.fit.incoherence
        )),
        unit: None,
        value_factor: None,
        value_min: Some(p.fit.min as f32),
        value_max: Some(p.fit.max as f32),
        value_offset: None,
        value_signed: None,
        value_precision: None,
        axis_x_offset: None,
        axis_y_offset: None,
        value_format: p.fit.is_float.then(|| "float32".to_string()),
        ..Default::default()
    }
}

struct PairHypothesis {
    /// Offsety GEOMETRYCZNE: pierwsza/druga oś w pamięci. Które z nich to
    /// X/Y rozstrzyga `layout` (mapowanie przy emisji).
    first_off: usize,
    second_off: usize,
    data_addr: usize,
    rows: usize,
    cols: usize,
    layout: &'static str,
    fit: TableFit,
    axis_q: f32,
    boundary_q: f32,
    score: f32,
}

/// Najlepsza interpretacja pary sąsiednich runów jako [oś][oś][tabela].
/// Granice runów są rozmyte o słowo (restart find_axis_runs cofa start,
/// koniec runu X mógł wchłonąć początek gładkiego wiersza tabeli), stąd
/// enumeracja małych korekt i wybór po score. Przy praktycznym remisie
/// wygrywa pełniejszy blok — hipotezy obcięte o słowo mają niemal
/// identyczny score, a systematycznie gubią wiersz/kolumnę.
fn best_pair_hypothesis(
    bytes: &[u8],
    area_end: usize,
    a: &AxisRun,
    b: &AxisRun,
    endian: GridEndian,
) -> Option<PairHypothesis> {
    let b_end = b.offset + b.len * 2;
    let mut best: Option<PairHypothesis> = None;
    for first_off in [a.offset, a.offset + 2] {
        for second_off in [b.offset, b.offset + 2] {
            if second_off <= first_off {
                continue;
            }
            let first_len = (second_off - first_off) / 2;
            for absorbed in 0..=MAX_ABSORBED_WORDS {
                let Some(second_len) = ((b_end - second_off) / 2).checked_sub(absorbed) else {
                    continue;
                };
                if !(MIN_AXIS_LEN..=MAX_AXIS_LEN).contains(&first_len)
                    || !(MIN_AXIS_LEN..=MAX_AXIS_LEN).contains(&second_len)
                {
                    continue;
                }
                let data_addr = second_off + second_len * 2;
                let Some(first) = decode_block(bytes, first_off, first_len, 2, endian) else {
                    continue;
                };
                let Some(second) = decode_block(bytes, second_off, second_len, 2, endian) else {
                    continue;
                };
                if !(is_smooth_axis(&first) && is_smooth_axis(&second)) {
                    continue;
                }
                let axis_q = (axis_quality(&first) + axis_quality(&second)) / 2.0;
                // [Y][X]: rows z pierwszej osi; [X][Y]: rows z drugiej.
                for (rows, cols, layout) in [
                    (first_len, second_len, "y+x+table"),
                    (second_len, first_len, "x+y+table"),
                ] {
                    let Some(fit) = best_table_fit(bytes, area_end, data_addr, rows, cols, endian)
                    else {
                        continue;
                    };
                    let boundary_q = seam_boundary_q(
                        bytes,
                        data_addr,
                        rows,
                        cols,
                        fit.elem,
                        fit.is_float,
                        endian,
                    );
                    let score = 0.35 * axis_q + 0.45 * fit.table_q() + 0.20 * boundary_q;
                    if score < MIN_SCORE {
                        continue;
                    }
                    let better = match &best {
                        None => true,
                        Some(h) => {
                            score > h.score + 0.005
                                || ((score - h.score).abs() <= 0.005
                                    && rows * cols > h.rows * h.cols)
                        }
                    };
                    if better {
                        best = Some(PairHypothesis {
                            first_off,
                            second_off,
                            data_addr,
                            rows,
                            cols,
                            layout,
                            fit,
                            axis_q,
                            boundary_q,
                            score,
                        });
                    }
                }
            }
        }
    }
    best
}

fn candidate_from_hypothesis(
    h: &PairHypothesis,
    endian: GridEndian,
    area_idx: usize,
    vendor_hint: Option<&str>,
    axis_labels: &Option<map_profiles::AxisLabels>,
    width: usize,
) -> InspectMapCandidate {
    // Adres osi wg interpretacji: w [Y][X] pierwsza oś to Y, w [X][Y] — X.
    let (axis_y_addr, axis_x_addr) = if h.layout == "y+x+table" {
        (h.first_off, h.second_off)
    } else {
        (h.second_off, h.first_off)
    };
    build_candidate(
        &CandidateParts {
            start: h.first_off,
            data_addr: h.data_addr,
            rows: h.rows,
            cols: h.cols,
            layout: h.layout,
            layout_variant: "axis_pair_v2",
            fit: &h.fit,
            axis_x_addr,
            axis_y_addr,
            axis_confidence: h.axis_q,
            boundary_q: h.boundary_q,
            score: h.score,
        },
        endian,
        area_idx,
        vendor_hint,
        axis_labels,
        width,
    )
}

/// Mapy-siostry za mapą GLUE (tor POINTER-lite): kolejne siatki o tym samym
/// stride tuż za zalążkiem, osie dobrane z puli (94% map EDC17 dzieli te
/// same pary osi — wzorzec os_matcher). Pewność osi = heurystyczna.
fn chain_candidates(
    bytes: &[u8],
    area_end: usize,
    seed: &PairHypothesis,
    endian: GridEndian,
    pool: &AxisPool,
    data_regions: &[(usize, usize)],
    area_idx: usize,
    vendor_hint: Option<&str>,
    axis_labels: &Option<map_profiles::AxisLabels>,
    width: usize,
) -> Vec<InspectMapCandidate> {
    let mut out = Vec::new();
    if pool.is_empty() {
        return out;
    }
    // data_regions współdzielone (posortowane, binary search w puli); tylko
    // regiony doklejane w trakcie TEGO łańcucha idą osobną małą listą —
    // klonowanie 10k regionów per seed było kwadratowe (review etapu 2).
    let mut extra: Vec<(usize, usize)> = Vec::with_capacity(MAX_CHAIN);
    let span = seed.rows * seed.cols * usize::from(seed.fit.elem);
    let mut next = seed.data_addr + span;
    for _ in 0..MAX_CHAIN {
        let Some(fit) = best_table_fit(bytes, area_end, next, seed.rows, seed.cols, endian) else {
            break;
        };
        // Siostra = ten sam typ komórek; zmiana elem/float oznacza inny blok.
        if fit.elem != seed.fit.elem || fit.is_float != seed.fit.is_float {
            break;
        }
        let data_end = next + span;
        extra.push((next, data_end));
        let Some(x) = pool.match_axis(seed.cols, next, data_regions, &extra, &[]) else {
            break;
        };
        let Some(y) = pool.match_axis(seed.rows, next, data_regions, &extra, &[x.offset]) else {
            break;
        };
        let axis_confidence = ((x.score + y.score) / 2.0 / POOL_CONF_NORM).clamp(0.0, 1.0);
        let boundary_q = seam_boundary_q(
            bytes,
            next,
            seed.rows,
            seed.cols,
            fit.elem,
            fit.is_float,
            endian,
        );
        let score = 0.35 * axis_confidence + 0.45 * fit.table_q() + 0.20 * boundary_q;
        if score < MIN_SCORE {
            break;
        }
        out.push(build_candidate(
            &CandidateParts {
                start: next,
                data_addr: next,
                rows: seed.rows,
                cols: seed.cols,
                layout: "pool+table",
                layout_variant: "axis_pool_v2",
                fit: &fit,
                axis_x_addr: x.offset,
                axis_y_addr: y.offset,
                axis_confidence,
                boundary_q,
                score,
            },
            endian,
            area_idx,
            vendor_hint,
            axis_labels,
            width,
        ));
        next = data_end;
    }
    out
}

fn candidate_endian(candidate: &InspectMapCandidate) -> Option<GridEndian> {
    match candidate.endian.as_str() {
        "lohi" => Some(GridEndian::Little),
        "hilo" => Some(GridEndian::Big),
        _ => None,
    }
}

fn candidate_table_region(candidate: &InspectMapCandidate) -> Option<(usize, usize)> {
    let rows = usize::from(candidate.rows);
    let cols = usize::from(candidate.cols);
    let elem = usize::from(candidate.word_size);
    if !(MIN_AXIS_LEN..=MAX_AXIS_LEN).contains(&rows)
        || !(MIN_AXIS_LEN..=MAX_AXIS_LEN).contains(&cols)
        || !matches!(elem, 1 | 2 | 4)
    {
        return None;
    }
    let table_len = rows.checked_mul(cols)?.checked_mul(elem)?;
    let end_exclusive = usize::try_from(candidate.end).ok()?.checked_add(1)?;
    let start = end_exclusive.checked_sub(table_len)?;
    Some((start, end_exclusive))
}

fn area_contains(area_start: usize, area_end: usize, start: usize, end: usize) -> bool {
    area_start <= start && start < end && end <= area_end
}

/// Dobiera osie z istniejącej puli do kandydatów tabel, które system już
/// znalazł inną ścieżką. To wypełnia lukę Bosch: oś może leżeć obok/w puli,
/// a nie tylko jako [Y][X] bezpośrednio przed tabelą albo siostra za GLUE.
pub fn attach_axis_pool_to_candidates(
    bytes: &[u8],
    data_areas: &[(u32, u32)],
    candidates: &[InspectMapCandidate],
    vendor_hint: Option<&str>,
    width: usize,
) -> Vec<InspectMapCandidate> {
    let emit_float = true;
    attach_axis_pool_to_candidates_opts(
        bytes,
        data_areas,
        candidates,
        vendor_hint,
        width,
        emit_float,
    )
}

fn attach_axis_pool_to_candidates_opts(
    bytes: &[u8],
    data_areas: &[(u32, u32)],
    candidates: &[InspectMapCandidate],
    vendor_hint: Option<&str>,
    width: usize,
    emit_float: bool,
) -> Vec<InspectMapCandidate> {
    if bytes.len() < 48 || data_areas.is_empty() || candidates.is_empty() {
        return Vec::new();
    }
    let axis_labels = map_profiles::axis_labels_for_vendor_hint(vendor_hint);
    let targets = detect_flash_base(bytes)
        .map(|base| pointer_targets(bytes, &find_pointer_tables(bytes, base, 8)))
        .unwrap_or_default();
    let mut out = Vec::new();
    for (area_idx, &(area_start, area_end)) in data_areas.iter().enumerate() {
        if area_end <= area_start {
            continue;
        }
        let (start, end) = (area_start as usize, area_end as usize);
        for endian in [GridEndian::Little, GridEndian::Big] {
            let scoped = candidates
                .iter()
                .filter(|candidate| candidate_endian(candidate) == Some(endian))
                .filter_map(|candidate| {
                    let region = candidate_table_region(candidate)?;
                    area_contains(start, end, region.0, region.1).then_some((candidate, region))
                })
                .collect::<Vec<_>>();
            if scoped.is_empty() {
                continue;
            }
            let runs = find_axis_runs(
                bytes,
                start,
                end,
                endian,
                MIN_AXIS_LEN,
                MAX_AXIS_LEN,
                REGULAR_FACTOR,
            );
            let data_regions = coalesce_regions(scoped.iter().map(|(_, region)| *region).collect());
            let pool_targets = if endian == GridEndian::Little {
                targets.clone()
            } else {
                Vec::new()
            };
            let pool = AxisPool::from_runs(bytes, &runs, pool_targets, &data_regions);
            if pool.is_empty() {
                continue;
            }
            for (candidate, (table_start, table_end)) in scoped {
                let rows = usize::from(candidate.rows);
                let cols = usize::from(candidate.cols);
                let Some(fit) = best_table_fit(bytes, end, table_start, rows, cols, endian) else {
                    continue;
                };
                if fit.elem != candidate.word_size || (fit.is_float && !emit_float) {
                    continue;
                }
                let extra = [(table_start, table_end)];
                let Some(x) = pool.match_axis(cols, table_start, &data_regions, &extra, &[]) else {
                    continue;
                };
                let Some(y) =
                    pool.match_axis(rows, table_start, &data_regions, &extra, &[x.offset])
                else {
                    continue;
                };
                if candidate.axis_x_addr == Some(x.offset as u32)
                    && candidate.axis_y_addr == Some(y.offset as u32)
                {
                    continue;
                }
                let axis_confidence = ((x.score + y.score) / 2.0 / POOL_CONF_NORM).clamp(0.0, 1.0);
                if axis_confidence < 0.58 {
                    continue;
                }
                let boundary_q = seam_boundary_q(
                    bytes,
                    table_start,
                    rows,
                    cols,
                    fit.elem,
                    fit.is_float,
                    endian,
                );
                let score = (candidate.score + 0.004 + 0.006 * axis_confidence).min(0.999);
                let mut attached = build_candidate(
                    &CandidateParts {
                        start: table_start,
                        data_addr: table_start,
                        rows,
                        cols,
                        layout: "pool+table",
                        layout_variant: "axis_pool_attach_v2",
                        fit: &fit,
                        axis_x_addr: x.offset,
                        axis_y_addr: y.offset,
                        axis_confidence,
                        boundary_q,
                        score,
                    },
                    endian,
                    area_idx,
                    vendor_hint,
                    &axis_labels,
                    width,
                );
                attached.block_start = Some(candidate.start);
                attached.block_end = Some(candidate.end);
                attached.block_len = Some(candidate.end - candidate.start + 1);
                attached.block_start_hex = Some(fmt_hex(width, candidate.start));
                attached.block_end_hex = Some(fmt_hex(width, candidate.end));
                attached.source_priority = Some(candidate.source_priority.unwrap_or(85).max(88));
                attached.description = Some(format!(
                    "Pool-axis attach {}x{} | base_layout={} | base_variant={} | endian {} | ws {}{} | axis_conf {:.3}",
                    rows,
                    cols,
                    candidate.layout,
                    candidate.layout_variant.as_deref().unwrap_or("unknown"),
                    endian.label(),
                    fit.elem,
                    if fit.is_float { " float32" } else { "" },
                    axis_confidence
                ));
                out.push(attached);
            }
        }
    }
    out
}

/// Para [wiersz][wiersz] tej samej mapy udająca [Y][X]: run poprzedzony >=2
/// przyległymi runami TEJ SAMEJ długości to wiersz gładkiej mapy (wiersze są
/// runami o okresie cols) — taka para potrafiła wygrać score'em z prawdziwą
/// siostrą z puli. Reguła działa TYLKO gdy a.len == b.len (wiersze mają równe
/// długości; osie [Y16][X15] nie) — pełny wariant wycinał na B20 prawdziwe
/// pary w "pociągach" map, gdzie oś Y sąsiaduje z wierszami poprzedniej mapy.
/// Skutek uboczny: pary wewnątrz puli RÓWNYCH osi też odpadają (FP sawtooth);
/// mapy kwadratowe w pociągach pokrywa łańcuch sióstr poprzedniego zalążka.
fn inside_row_block(runs: &[AxisRun], idx: usize) -> bool {
    if runs.get(idx + 1).map_or(true, |b| b.len != runs[idx].len) {
        return false;
    }
    let len = runs[idx].len;
    let mut cur = idx;
    let mut count = 0;
    while cur > 0 {
        let (prev, this) = (&runs[cur - 1], &runs[cur]);
        let prev_end = prev.offset + prev.len * 2;
        let adjacent = this.offset == prev_end || this.offset + 2 == prev_end;
        if !adjacent || prev.len != len {
            return false;
        }
        count += 1;
        if count >= 2 {
            return true;
        }
        cur -= 1;
    }
    false
}

fn overlaps(a: &InspectMapCandidate, b: &InspectMapCandidate) -> bool {
    let overlap_start = a.start.max(b.start);
    let overlap_end = a.end.min(b.end);
    if overlap_end < overlap_start {
        return false;
    }
    let overlap = (overlap_end - overlap_start + 1) as f32;
    let base = a.len.min(b.len) as f32;
    base > 0.0 && overlap / base >= 0.45
}

/// Dokłada `extra` do `base`, pomijając kandydatów pokrywających się >=45%
/// z już obecnymi — ten sam NMS co wewnętrzny (v2 ma pierwszeństwo przy
/// scalaniu z v1, bo score obu silników nie są wzajemnie skalibrowane).
pub fn append_candidates_nms(base: &mut Vec<InspectMapCandidate>, extra: Vec<InspectMapCandidate>) {
    // Only nearby accepted intervals can intersect a new candidate. Retain the
    // ranking order and the original overlap threshold without a global result cap.
    use std::collections::BTreeMap;
    let mut by_start: BTreeMap<u32, usize> = base
        .iter()
        .enumerate()
        .map(|(index, candidate)| (candidate.start, index))
        .collect();
    let mut longest = base
        .iter()
        .map(|candidate| candidate.len)
        .max()
        .unwrap_or(0);
    for candidate in extra {
        let earliest = candidate.start.saturating_sub(longest.saturating_sub(1));
        let duplicate = by_start
            .range(earliest..=candidate.end)
            .any(|(_, &index)| overlaps(&candidate, &base[index]));
        if !duplicate {
            longest = longest.max(candidate.len);
            by_start.insert(candidate.start, base.len());
            base.push(candidate);
        }
    }
}

/// Detektor 2.0: pary sąsiednich runów osi (find_axis_runs) jako zalążki map
/// o elastycznych wymiarach + łańcuchy map-sióstr z osiami z puli.
/// Kontrakt wyjścia jak detect_map_candidates z v1.
///
/// The native editor supports IEEE float32 cells.
pub fn detect_map_candidates_v2(
    bytes: &[u8],
    data_areas: &[(u32, u32)],
    vendor_hint: Option<&str>,
    width: usize,
) -> Vec<InspectMapCandidate> {
    let emit_float = true;
    detect_map_candidates_v2_opts(bytes, data_areas, vendor_hint, width, emit_float)
}

pub(crate) fn detect_map_candidates_v2_opts(
    bytes: &[u8],
    data_areas: &[(u32, u32)],
    vendor_hint: Option<&str>,
    width: usize,
    emit_float: bool,
) -> Vec<InspectMapCandidate> {
    if bytes.len() < 48 || data_areas.is_empty() {
        return Vec::new();
    }
    let axis_labels = map_profiles::axis_labels_for_vendor_hint(vendor_hint);
    // Cele flash-pointerów (TriCore/LE) jako prior lokalizacji osi w puli.
    let targets = detect_flash_base(bytes)
        .map(|base| pointer_targets(bytes, &find_pointer_tables(bytes, base, 8)))
        .unwrap_or_default();
    let mut out: Vec<InspectMapCandidate> = Vec::new();
    for (area_idx, &(area_start, area_end)) in data_areas.iter().enumerate() {
        if area_end <= area_start {
            continue;
        }
        let (start, end) = (area_start as usize, area_end as usize);
        for endian in [GridEndian::Little, GridEndian::Big] {
            let runs = find_axis_runs(
                bytes,
                start,
                end,
                endian,
                MIN_AXIS_LEN,
                MAX_AXIS_LEN,
                REGULAR_FACTOR,
            );
            // Przebieg 1: zalążki GLUE (pary osi).
            let mut seeds: Vec<PairHypothesis> = Vec::new();
            for i in 1..runs.len() {
                let (a, b) = (&runs[i - 1], &runs[i]);
                let a_end = a.offset + a.len * 2;
                // Styk dokładny albo overlap o słowo (restart runu w find_axis_runs).
                if b.offset != a_end && b.offset + 2 != a_end {
                    continue;
                }
                if inside_row_block(&runs, i - 1) {
                    continue;
                }
                if let Some(h) = best_pair_hypothesis(bytes, end, a, b, endian) {
                    if h.fit.is_float && !emit_float {
                        continue; // float = tylko filtr anty-mislabel (patrz doc)
                    }
                    out.push(candidate_from_hypothesis(
                        &h,
                        endian,
                        area_idx,
                        vendor_hint,
                        &axis_labels,
                        width,
                    ));
                    seeds.push(h);
                }
            }
            // Przebieg 2: pula bez wierszy znanych map, potem łańcuchy sióstr.
            let data_regions = coalesce_regions(
                seeds
                    .iter()
                    .map(|h| {
                        let span = h.rows * h.cols * usize::from(h.fit.elem);
                        (h.data_addr, h.data_addr + span)
                    })
                    .collect(),
            );
            let pool_targets = if endian == GridEndian::Little {
                targets.clone()
            } else {
                Vec::new()
            };
            let pool = AxisPool::from_runs(bytes, &runs, pool_targets, &data_regions);
            for seed in &seeds {
                out.extend(chain_candidates(
                    bytes,
                    end,
                    seed,
                    endian,
                    &pool,
                    &data_regions,
                    area_idx,
                    vendor_hint,
                    &axis_labels,
                    width,
                ));
            }
        }
    }
    let attached = attach_axis_pool_to_candidates_opts(
        bytes,
        data_areas,
        &out,
        vendor_hint,
        width,
        emit_float,
    );
    out.extend(attached);
    out.sort_by(|a, b| {
        b.score
            .total_cmp(&a.score)
            .then_with(|| a.start.cmp(&b.start))
    });
    let mut filtered: Vec<InspectMapCandidate> = Vec::new();
    append_candidates_nms(&mut filtered, out);
    filtered
}

#[cfg(test)]
mod tests {
    use super::*;

    fn encode_u16(vals: &[i64], endian: GridEndian) -> Vec<u8> {
        let mut out = Vec::new();
        for &v in vals {
            match endian {
                GridEndian::Little => out.extend_from_slice(&(v as u16).to_le_bytes()),
                GridEndian::Big => out.extend_from_slice(&(v as u16).to_be_bytes()),
            }
        }
        out
    }

    /// Niepłaska powierzchnia rows x cols (wypukła w c — czysta liniowa rampa
    /// to znany degenerat metryki niegładkości).
    fn curved_map(rows: usize, cols: usize) -> Vec<i64> {
        curved_map_from(900, rows, cols)
    }

    fn curved_map_from(base: i64, rows: usize, cols: usize) -> Vec<i64> {
        (0..rows)
            .flat_map(|r| (0..cols).map(move |c| base + (r as i64) * 40 + ((c * c) as i64) * 3))
            .collect()
    }

    fn jagged(n: usize) -> Vec<i64> {
        (0..n)
            .map(|i| {
                if i % 2 == 0 {
                    137 + (i as i64) * 7
                } else {
                    52000 - (i as i64) * 11
                }
            })
            .collect()
    }

    /// Obraz: [szum][oś Y][oś X][tabela][szum], zwraca
    /// (bytes, y_off, x_off, data_addr).
    fn glued_image(
        y_axis: &[i64],
        x_axis: &[i64],
        table_bytes: &[u8],
        endian: GridEndian,
    ) -> (Vec<u8>, usize, usize, usize) {
        let mut bytes = encode_u16(&jagged(40), endian);
        let y_off = bytes.len();
        bytes.extend(encode_u16(y_axis, endian));
        let x_off = bytes.len();
        bytes.extend(encode_u16(x_axis, endian));
        let data_addr = bytes.len();
        bytes.extend_from_slice(table_bytes);
        bytes.extend(encode_u16(&jagged(40), endian));
        bytes.resize(bytes.len().max(0x2000), 0);
        (bytes, y_off, x_off, data_addr)
    }

    fn detect(bytes: &[u8]) -> Vec<InspectMapCandidate> {
        detect_map_candidates_v2(bytes, &[(0, bytes.len() as u32)], None, 6)
    }

    #[test]
    fn finds_flexible_dims_absent_from_v1_shape_list() {
        // 11x14 — kształt spoza każdej listy vendorowej v1.
        let y: Vec<i64> = (0..11).map(|i| 1000 + i * 320).collect();
        let x: Vec<i64> = (0..14).map(|i| 40 + i * 25).collect();
        let table = encode_u16(&curved_map(11, 14), GridEndian::Little);
        let (bytes, y_off, x_off, data_addr) = glued_image(&y, &x, &table, GridEndian::Little);

        let found = detect(&bytes);
        let hit = found
            .iter()
            .find(|c| c.rows == 11 && c.cols == 14)
            .unwrap_or_else(|| panic!("brak 11x14 w {found:?}"));
        assert_eq!(hit.word_size, 2);
        assert_eq!(hit.endian, "lohi");
        assert_eq!(hit.layout, "y+x+table");
        assert_eq!(hit.axis_y_addr, Some(y_off as u32));
        assert_eq!(hit.axis_x_addr, Some(x_off as u32));
        assert_eq!(hit.start, y_off as u32);
        assert_eq!(hit.end, (data_addr + 11 * 14 * 2 - 1) as u32);
        assert_eq!(hit.source.as_deref(), Some("map_detect_v2"));
        assert_eq!(hit.value_format, None);
    }

    #[test]
    fn accepts_descending_y_axis() {
        // Malejąca oś (Denso) — v1 (axis_score, tylko rosnące) ją odrzucał.
        let y: Vec<i64> = (0..12).map(|i| 6000 - i * 250).collect();
        let x: Vec<i64> = (0..14).map(|i| i * 10).collect();
        let table = encode_u16(&curved_map(12, 14), GridEndian::Little);
        let (bytes, ..) = glued_image(&y, &x, &table, GridEndian::Little);

        let found = detect(&bytes);
        assert!(
            found.iter().any(|c| c.rows == 12 && c.cols == 14),
            "brak 12x14 w {found:?}"
        );
    }

    #[test]
    fn word_size_u8_table_resolved_by_content() {
        let y: Vec<i64> = (0..10).map(|i| 800 + i * 400).collect();
        let x: Vec<i64> = (0..12).map(|i| 100 + i * 50).collect();
        const CURVE: [i64; 12] = [0, 2, 5, 9, 14, 20, 27, 35, 44, 54, 65, 77];
        let table: Vec<u8> = (0..10)
            .flat_map(|r| CURVE.iter().map(move |&c| (20 + r * 12 + c) as u8))
            .collect();
        let (bytes, ..) = glued_image(&y, &x, &table, GridEndian::Little);

        let found = detect(&bytes);
        let hit = found
            .iter()
            .find(|c| c.rows == 10 && c.cols == 12)
            .unwrap_or_else(|| panic!("brak 10x12 w {found:?}"));
        assert_eq!(
            hit.word_size, 1,
            "u8 tabela opisana jako ws={}",
            hit.word_size
        );
    }

    fn float_image() -> Vec<u8> {
        // MD1/MG1: tabela f32. Wartości przez wiele binad (12.5..~735) —
        // całkowita interpretacja u32 zniekształca odstępy, float wygrywa.
        let y: Vec<i64> = (0..10).map(|i| 900 + i * 350).collect();
        let x: Vec<i64> = (0..12).map(|i| 80 + i * 60).collect();
        let mut table = Vec::new();
        for r in 0..10 {
            for c in 0..12usize {
                let v = 12.5_f32 + (r as f32) * 37.0 + ((c * c) as f32) * 3.25;
                table.extend_from_slice(&v.to_le_bytes());
            }
        }
        glued_image(&y, &x, &table, GridEndian::Little).0
    }

    #[test]
    fn float32_table_resolved_by_content_behind_flag() {
        let bytes = float_image();
        let found =
            detect_map_candidates_v2_opts(&bytes, &[(0, bytes.len() as u32)], None, 6, true);
        let hit = found
            .iter()
            .find(|c| c.rows == 10 && c.cols == 12)
            .unwrap_or_else(|| panic!("brak 10x12 w {found:?}"));
        assert_eq!(hit.word_size, 4);
        assert_eq!(hit.value_format.as_deref(), Some("float32"));
        assert!(hit.value_min.unwrap() > 12.0 && hit.value_min.unwrap() < 13.0);
    }

    #[test]
    fn float32_not_emitted_by_default_nor_mislabeled_as_u32() {
        // Edytor nie umie float (dekoduje u32, clampuje do value_min/max) —
        // domyślnie kandydat float NIE wychodzi, a mapa float nie może też
        // wyjść przemianowana na całkowitą (mislabel = zniszczenie kalibracji).
        let bytes = float_image();
        let found =
            detect_map_candidates_v2_opts(&bytes, &[(0, bytes.len() as u32)], None, 6, false);
        assert!(
            !found
                .iter()
                .any(|c| c.rows == 10 && c.cols == 12 && c.word_size >= 2),
            "mapa float wyszla mimo flagi OFF: {found:?}"
        );
    }

    #[test]
    fn finds_big_endian_pair() {
        let y: Vec<i64> = (0..11).map(|i| 1000 + i * 320).collect();
        let x: Vec<i64> = (0..14).map(|i| 40 + i * 25).collect();
        let table = encode_u16(&curved_map(11, 14), GridEndian::Big);
        let (bytes, ..) = glued_image(&y, &x, &table, GridEndian::Big);

        let found = detect(&bytes);
        let hit = found
            .iter()
            .find(|c| c.rows == 11 && c.cols == 14)
            .unwrap_or_else(|| panic!("brak 11x14 BE w {found:?}"));
        assert_eq!(hit.endian, "hilo");
    }

    #[test]
    fn chain_sibling_gets_pool_axes() {
        // [Y][X][T1][T2]: T2 bez własnych osi tuż za T1 — łańcuch ma dokleić
        // T2 z osiami wskazującymi na osie T1 (pula, pewność heurystyczna).
        let y: Vec<i64> = (0..10).map(|i| 700 + i * 320).collect();
        let x: Vec<i64> = (0..12).map(|i| 100 + i * 45).collect();
        let mut table = encode_u16(&curved_map(10, 12), GridEndian::Little);
        table.extend(encode_u16(
            &curved_map_from(2600, 10, 12),
            GridEndian::Little,
        ));
        let (bytes, y_off, x_off, data_addr) = glued_image(&y, &x, &table, GridEndian::Little);
        let t2_addr = data_addr + 10 * 12 * 2;

        let found = detect(&bytes);
        let sibling = found
            .iter()
            .find(|c| {
                c.start as usize == t2_addr && c.layout_variant.as_deref() == Some("axis_pool_v2")
            })
            .unwrap_or_else(|| panic!("brak siostry @0x{t2_addr:X} w {found:?}"));
        assert_eq!(sibling.rows, 10);
        assert_eq!(sibling.cols, 12);
        assert_eq!(sibling.layout, "pool+table");
        assert_eq!(
            sibling.axis_y_addr,
            Some(y_off as u32),
            "oś Y z puli = oś T1"
        );
        assert_eq!(
            sibling.axis_x_addr,
            Some(x_off as u32),
            "oś X z puli = oś T1"
        );
        let conf = sibling.axis_confidence.expect("confidence");
        assert!(
            conf > 0.0 && conf < 1.0,
            "pewność heurystyczna, nie twarda: {conf}"
        );
    }

    #[test]
    fn noise_yields_nothing() {
        let bytes = encode_u16(&jagged(0x2000), GridEndian::Little);
        assert!(detect(&bytes).is_empty());
    }

    #[test]
    fn axis_ramp_as_table_rejected() {
        // Za parą osi leży kolejna DŁUGA regularna rampa (pula osi), nie mapa —
        // czysty ramp 1D nie może przejść jako tabela.
        let y: Vec<i64> = (0..8).map(|i| 1000 + i * 300).collect();
        let x: Vec<i64> = (0..8).map(|i| 50 + i * 40).collect();
        let ramp: Vec<i64> = (0..64).map(|i| 2000 + i * 55).collect();
        let table = encode_u16(&ramp, GridEndian::Little);
        let (bytes, _, _, data_addr) = glued_image(&y, &x, &table, GridEndian::Little);

        let found = detect(&bytes);
        assert!(
            !found.iter().any(|c| {
                c.axis_x_addr.zip(c.axis_y_addr).map_or(false, |(xa, ya)| {
                    (xa as usize) < data_addr && (ya as usize) < data_addr
                }) && c.rows == 8
                    && c.cols == 8
                    && c.layout_variant.as_deref() == Some("axis_pair_v2")
            }),
            "rampa 1D przeszla jako tabela 8x8: {found:?}"
        );
    }

    #[test]
    fn filler_dominated_table_rejected() {
        // Po osiach głównie stały filler: niegładkość bliska zeru (diff 0),
        // ale frakcja dynamicznych wierszy musi to ubić.
        let y: Vec<i64> = (0..10).map(|i| 1000 + i * 300).collect();
        let x: Vec<i64> = (0..12).map(|i| 50 + i * 40).collect();
        let mut table_vals = curved_map(2, 12);
        table_vals.extend(std::iter::repeat(0xC3C3).take(8 * 12));
        let table = encode_u16(&table_vals, GridEndian::Little);
        let (bytes, _, _, data_addr) = glued_image(&y, &x, &table, GridEndian::Little);

        let found = detect(&bytes);
        assert!(
            !found
                .iter()
                .any(|c| c.rows == 10 && c.cols == 12 && (c.start as usize) < data_addr),
            "tabela z fillerem 0xC3 przeszla: {found:?}"
        );
    }

    #[test]
    fn pool_sawtooth_completes_bounded() {
        // A repetitive axis pool is not a sequence of independent tables.
        let mut vals = Vec::with_capacity(0x8000);
        for _ in 0..0x2000 {
            vals.extend((0..4).map(|i| 500 + i * 400));
        }
        let bytes = encode_u16(&vals, GridEndian::Little);
        let found = detect(&bytes);
        for i in 0..found.len() {
            assert!(found[i + 1..]
                .iter()
                .all(|other| !overlaps(&found[i], other)));
        }
    }

    #[test]
    fn pool_attach_adds_external_axes_to_known_table_candidate() {
        let rows = 5usize;
        let cols = 6usize;
        let y: Vec<i64> = (0..rows).map(|i| 1000 + i as i64 * 250).collect();
        let x: Vec<i64> = (0..cols).map(|i| i as i64 * 500).collect();
        let mut bytes = vec![0u8; 0x100];
        let y_off = bytes.len();
        bytes.extend(encode_u16(&y, GridEndian::Little));
        bytes.resize(0x180, 0);
        let x_off = bytes.len();
        bytes.extend(encode_u16(&x, GridEndian::Little));
        bytes.resize(0x300, 0);
        let data_addr = bytes.len();
        bytes.extend(encode_u16(
            &curved_map_from(700, rows, cols),
            GridEndian::Little,
        ));
        bytes.resize(0x2000, 0);

        let fit = best_table_fit(
            &bytes,
            bytes.len(),
            data_addr,
            rows,
            cols,
            GridEndian::Little,
        )
        .expect("table fit");
        let candidate = build_candidate(
            &CandidateParts {
                start: data_addr,
                data_addr,
                rows,
                cols,
                layout: "table-only",
                layout_variant: "test_table",
                fit: &fit,
                axis_x_addr: data_addr,
                axis_y_addr: data_addr,
                axis_confidence: 0.0,
                boundary_q: 1.0,
                score: 0.75,
            },
            GridEndian::Little,
            0,
            Some("BOSCH"),
            &None,
            6,
        );

        let attached = attach_axis_pool_to_candidates(
            &bytes,
            &[(0, bytes.len() as u32)],
            &[candidate],
            Some("BOSCH"),
            6,
        );
        let hit = attached
            .iter()
            .find(|c| c.layout_variant.as_deref() == Some("axis_pool_attach_v2"))
            .unwrap_or_else(|| panic!("missing attach candidate in {attached:?}"));
        assert_eq!(hit.start as usize, data_addr);
        assert_eq!(hit.axis_x_addr, Some(x_off as u32));
        assert_eq!(hit.axis_y_addr, Some(y_off as u32));
    }

    #[test]
    fn nms_appends_only_non_overlapping() {
        let y: Vec<i64> = (0..11).map(|i| 1000 + i * 320).collect();
        let x: Vec<i64> = (0..14).map(|i| 40 + i * 25).collect();
        let table = encode_u16(&curved_map(11, 14), GridEndian::Little);
        let (bytes, ..) = glued_image(&y, &x, &table, GridEndian::Little);

        let mut base = detect(&bytes);
        assert!(!base.is_empty());
        let len_before = base.len();
        let dup = base.clone();
        append_candidates_nms(&mut base, dup);
        assert_eq!(base.len(), len_before, "duplikaty przeszly przez NMS");
    }
}
