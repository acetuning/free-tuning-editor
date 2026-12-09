//! Wymiary i granice map z surowych bitów — rdzeń detekcji 2.0.
//!
//! Metryka: znormalizowana NIEGŁADKOŚĆ SIATKI — (mean|Δ| wzdłuż wierszy +
//! mean|Δ| wzdłuż kolumn) / zakres wartości. Minimum po (elem, cols, endian)
//! odtwarza wymiary mapy bez CSV i bez osi. Normalizacja przez zakres czyni
//! metrykę porównywalną między szerokościami słowa — to ona rozstrzyga
//! u8 vs u16 vs u32 tam, gdzie progi absolutne są ślepe.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum GridEndian {
    Little,
    Big,
}

impl GridEndian {
    pub fn label(self) -> &'static str {
        match self {
            Self::Little => "lohi",
            Self::Big => "hilo",
        }
    }
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct GridShape {
    pub elem_size: u8,
    pub cols: usize,
    pub rows: usize,
    pub endian: GridEndian,
    /// Znormalizowana niegładkość siatki dla tego kształtu (mniejsza = lepsza).
    pub incoherence: f64,
}

/// Dekoduje `n` komórek od `off`; None gdy blok wykracza poza obraz.
pub fn decode_block(
    bytes: &[u8],
    off: usize,
    n: usize,
    elem: u8,
    endian: GridEndian,
) -> Option<Vec<i64>> {
    let width = usize::from(elem);
    let total = n.checked_mul(width)?;
    let end = off.checked_add(total)?;
    if end > bytes.len() || !matches!(elem, 1 | 2 | 4) {
        return None;
    }
    let mut out = Vec::with_capacity(n);
    for idx in 0..n {
        let p = off + idx * width;
        let value = match (elem, endian) {
            (1, _) => i64::from(bytes[p]),
            (2, GridEndian::Little) => i64::from(u16::from_le_bytes([bytes[p], bytes[p + 1]])),
            (2, GridEndian::Big) => i64::from(u16::from_be_bytes([bytes[p], bytes[p + 1]])),
            (4, GridEndian::Little) => i64::from(u32::from_le_bytes([
                bytes[p],
                bytes[p + 1],
                bytes[p + 2],
                bytes[p + 3],
            ])),
            (4, GridEndian::Big) => i64::from(u32::from_be_bytes([
                bytes[p],
                bytes[p + 1],
                bytes[p + 2],
                bytes[p + 3],
            ])),
            _ => return None,
        };
        out.push(value);
    }
    Some(out)
}

/// Znormalizowana niegładkość siatki przy szerokości `cols`.
/// `f64::INFINITY` gdy siatka za mała, żeby metryka miała sens (rows<3, cols<2).
pub fn grid_incoherence(vals: &[i64], cols: usize) -> f64 {
    if cols < 2 {
        return f64::INFINITY;
    }
    let rows = vals.len() / cols;
    if rows < 3 {
        return f64::INFINITY;
    }
    let g = &vals[..rows * cols];
    let min = g.iter().copied().min().unwrap_or(0);
    let max = g.iter().copied().max().unwrap_or(0);
    let range = (max - min).max(1) as f64;
    let mut row_sum = 0.0f64;
    for r in 0..rows {
        for c in 1..cols {
            row_sum += (g[r * cols + c] - g[r * cols + c - 1]).abs() as f64;
        }
    }
    let row_mean = row_sum / (rows * (cols - 1)) as f64;
    let mut col_sum = 0.0f64;
    for r in 1..rows {
        for c in 0..cols {
            col_sum += (g[r * cols + c] - g[(r - 1) * cols + c]).abs() as f64;
        }
    }
    let col_mean = col_sum / ((rows - 1) * cols) as f64;
    (row_mean + col_mean) / range
}

/// Odtwarza (elem, cols, endian) z bitów: minimum niegładkości po dzielnikach
/// `ncells` w [cols_lo, cols_hi] i po (elem, endian).
pub fn best_grid(
    bytes: &[u8],
    off: usize,
    ncells: usize,
    elems: &[u8],
    cols_lo: usize,
    cols_hi: usize,
) -> Option<GridShape> {
    let mut best: Option<GridShape> = None;
    for &elem in elems {
        let endians: &[GridEndian] = if elem == 1 {
            &[GridEndian::Little]
        } else {
            &[GridEndian::Little, GridEndian::Big]
        };
        for &endian in endians {
            let Some(vals) = decode_block(bytes, off, ncells, elem, endian) else {
                continue;
            };
            for cols in cols_lo..=cols_hi {
                if ncells % cols != 0 {
                    continue;
                }
                let incoherence = grid_incoherence(&vals, cols);
                if !incoherence.is_finite() {
                    continue;
                }
                if best.map_or(true, |b| incoherence < b.incoherence) {
                    best = Some(GridShape {
                        elem_size: elem,
                        cols,
                        rows: ncells / cols,
                        endian,
                        incoherence,
                    });
                }
            }
        }
    }
    best
}

/// Czy ciąg 1D wygląda jak OŚ: monotoniczny (rosnący LUB malejący) albo stały,
/// z regularnym krokiem. Nie zakłada kierunku — Denso ma osie malejące, które
/// map_detect.rs odrzucał (audyt 2026-07-02).
pub fn is_smooth_axis(values: &[i64]) -> bool {
    is_smooth_axis_with(values, 0.25, 0.85)
}

pub fn is_smooth_axis_with(values: &[i64], max_rel_jitter: f64, min_mono_frac: f64) -> bool {
    let n = values.len();
    if n < 3 {
        return false;
    }
    let diffs: Vec<i64> = values.windows(2).map(|w| w[1] - w[0]).collect();
    if diffs.iter().all(|&d| d == 0) {
        return true; // oś stała (np. jeden punkt pracy)
    }
    let pos = diffs.iter().filter(|&&d| d > 0).count();
    let neg = diffs.iter().filter(|&&d| d < 0).count();
    let mono_frac = pos.max(neg) as f64 / diffs.len() as f64;
    let min = values.iter().copied().min().unwrap_or(0);
    let max = values.iter().copied().max().unwrap_or(0);
    let range = (max - min).max(1) as f64;
    let nonzero: Vec<i64> = diffs
        .iter()
        .copied()
        .filter(|&d| d != 0)
        .map(i64::abs)
        .collect();
    if nonzero.is_empty() {
        return false;
    }
    let mean_step = nonzero.iter().sum::<i64>() as f64 / nonzero.len() as f64;
    let jitter = (nonzero.iter().copied().max().unwrap_or(0)
        - nonzero.iter().copied().min().unwrap_or(0)) as f64
        / range;
    mono_frac >= min_mono_frac && jitter <= max_rel_jitter && mean_step > 0.0
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GluedAxes {
    pub x_off: usize,
    pub y_off: usize,
    pub x_values: Vec<i64>,
    pub y_values: Vec<i64>,
    /// Początek pełnego bloku mapy (oś Y): [oś Y: rows][oś X: cols][dane].
    pub full_block_start: usize,
}

/// Osie PRZYKLEJONE tuż przed danymi w układzie [oś Y: rows][oś X: cols][dane]
/// (potwierdzony EXACT na EDC17: turbo 16x16, fuel limiter 24x12; kolejność
/// zawsze [Y][X]). Pokrywa ~11% map EDC17 — reszta odwołuje się do wspólnej
/// puli osi (osobny mechanizm, poza tym modułem).
pub fn find_glued_axes(
    image: &[u8],
    data_addr: usize,
    rows: usize,
    cols: usize,
    elem: u8,
    endian: GridEndian,
) -> Option<GluedAxes> {
    let width = usize::from(elem);
    let x_off = data_addr.checked_sub(cols.checked_mul(width)?)?;
    let y_off = x_off.checked_sub(rows.checked_mul(width)?)?;
    let x_values = decode_block(image, x_off, cols, elem, endian)?;
    let y_values = decode_block(image, y_off, rows, elem, endian)?;
    if !(is_smooth_axis(&x_values) && is_smooth_axis(&y_values)) {
        return None;
    }
    Some(GluedAxes {
        x_off,
        y_off,
        x_values,
        y_values,
        full_block_start: y_off,
    })
}

/// Koniec danych mapy (exclusive).
pub fn map_end(start: usize, rows: usize, cols: usize, elem: u8) -> usize {
    start + rows * cols * usize::from(elem)
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct AxisRun {
    /// Offset bajtowy początku ciągu.
    pub offset: usize,
    /// Długość w słowach.
    pub len: usize,
    pub endian: GridEndian,
}

/// Detektor OSI Z BITÓW BEZ CSV (port find_axis_runs z wzorca, + endian):
/// maksymalne ściśle-monotoniczne ciągi u16 o REGULARNYM kroku (max krok
/// <= regular_factor * średni krok), długości [min_len, max_len]. Akceptuje
/// rosnące i malejące. Uwaga wzorca: łapie też wewnętrzne rampy map — sygnałem
/// jest sąsiedztwo dwóch runów [Y][X] przed tabelą, nie pojedynczy run.
pub fn find_axis_runs(
    bytes: &[u8],
    range_start: usize,
    range_end: usize,
    endian: GridEndian,
    min_len: usize,
    max_len: usize,
    regular_factor: f64,
) -> Vec<AxisRun> {
    let lo = range_start.min(bytes.len());
    let hi = range_end.min(bytes.len());
    let n = (hi.saturating_sub(lo)) / 2;
    if n < 2 {
        return Vec::new();
    }
    let word = |idx: usize| -> i64 {
        let p = lo + idx * 2;
        match endian {
            GridEndian::Little => i64::from(u16::from_le_bytes([bytes[p], bytes[p + 1]])),
            GridEndian::Big => i64::from(u16::from_be_bytes([bytes[p], bytes[p + 1]])),
        }
    };
    let mut runs = Vec::new();
    let push_run = |run_start: usize, run_end: usize, runs: &mut Vec<AxisRun>| {
        let len = run_end - run_start;
        if len >= min_len && len <= max_len {
            runs.push(AxisRun {
                offset: lo + run_start * 2,
                len,
                endian,
            });
        }
    };
    // Run rośnie, dopóki krok trzyma kierunek I regularność (przyrostowa
    // średnia). Łamanie TYLKO na zmianie kierunku doklejało
    // pojedynczy wielki skok w szum tego samego znaku i ubijało całą oś.
    let mut start = 0usize;
    let mut dirn = 0i64;
    let mut step_sum = 0i64;
    let mut step_count = 0usize;
    let mut i = 1usize;
    while i < n {
        let d = word(i) - word(i - 1);
        let sd = d.signum();
        let regular = step_count == 0
            || (d.abs() as f64) <= regular_factor * (step_sum as f64 / step_count as f64 + 1.0);
        if sd != 0 && (dirn == 0 || sd == dirn) && regular {
            dirn = sd;
            step_sum += d.abs();
            step_count += 1;
            i += 1;
            continue;
        }
        push_run(start, i, &mut runs);
        if sd == 0 {
            start = i;
            i += 1;
        } else {
            // Restart od poprzedniego słowa — bieżący krok oceni się ponownie
            // ze świeżym stanem (dirn=0, licznik od zera); pętla robi postęp,
            // bo świeży stan zawsze akceptuje niezerowy krok.
            start = i - 1;
        }
        dirn = 0;
        step_sum = 0;
        step_count = 0;
    }
    push_run(start, n, &mut runs);
    runs
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct CoherenceBreak {
    pub at_map: f64,
    pub after_end: f64,
    pub breaks: bool,
}

/// Sygnał końca mapy: niegładkość na mapie vs tuż ZA końcem przy tym samym
/// stride. Skok >1.5x = granica (następny blok nie pasuje do tej szerokości).
pub fn coherence_break(
    bytes: &[u8],
    start: usize,
    rows: usize,
    cols: usize,
    elem: u8,
    endian: GridEndian,
) -> Option<CoherenceBreak> {
    let n = rows.checked_mul(cols)?;
    let end = map_end(start, rows, cols, elem);
    let here = grid_incoherence(&decode_block(bytes, start, n, elem, endian)?, cols);
    let after = decode_block(bytes, end, n, elem, endian)
        .map(|vals| grid_incoherence(&vals, cols))
        .unwrap_or(f64::INFINITY);
    Some(CoherenceBreak {
        at_map: here,
        after_end: after,
        breaks: after > here * 1.5,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Syntetyczna gładka mapa rows x cols: baza + rampa wierszowa + kolumnowa.
    fn smooth_map(rows: usize, cols: usize) -> Vec<i64> {
        let mut out = Vec::with_capacity(rows * cols);
        for r in 0..rows {
            for c in 0..cols {
                out.push(900 + (r as i64) * 40 + (c as i64) * 12);
            }
        }
        out
    }

    fn encode(vals: &[i64], elem: u8, endian: GridEndian) -> Vec<u8> {
        let mut out = Vec::new();
        for &v in vals {
            match (elem, endian) {
                (1, _) => out.push(v as u8),
                (2, GridEndian::Little) => out.extend_from_slice(&(v as u16).to_le_bytes()),
                (2, GridEndian::Big) => out.extend_from_slice(&(v as u16).to_be_bytes()),
                (4, GridEndian::Little) => out.extend_from_slice(&(v as u32).to_le_bytes()),
                (4, GridEndian::Big) => out.extend_from_slice(&(v as u32).to_be_bytes()),
                _ => unreachable!(),
            }
        }
        out
    }

    #[test]
    fn best_grid_recovers_u16_le_shape() {
        let vals = smooth_map(16, 12);
        let bytes = encode(&vals, 2, GridEndian::Little);
        let shape = best_grid(&bytes, 0, 16 * 12, &[1, 2], 4, 64).expect("shape");
        assert_eq!(shape.elem_size, 2);
        assert_eq!(shape.cols, 12);
        assert_eq!(shape.rows, 16);
        assert_eq!(shape.endian, GridEndian::Little);
    }

    #[test]
    fn best_grid_recovers_u16_be_shape() {
        let vals = smooth_map(16, 16);
        let bytes = encode(&vals, 2, GridEndian::Big);
        let shape = best_grid(&bytes, 0, 16 * 16, &[1, 2], 4, 64).expect("shape");
        assert_eq!(shape.elem_size, 2);
        assert_eq!(shape.cols, 16);
        assert_eq!(shape.endian, GridEndian::Big);
    }

    #[test]
    fn best_grid_recovers_u8_shape() {
        // Niepłaska powierzchnia (wypukła w c): idealnie liniowa rampa to znany
        // degenerat metryki (preferuje najwęższe cols) — realne mapy nim nie są.
        const CURVE: [i64; 8] = [0, 2, 5, 9, 14, 20, 27, 35];
        let mut vals = Vec::with_capacity(12 * 8);
        for r in 0..12i64 {
            for c in 0..8usize {
                vals.push(20 + r * 8 + CURVE[c]);
            }
        }
        let bytes = encode(&vals, 1, GridEndian::Little);
        let shape = best_grid(&bytes, 0, 12 * 8, &[1, 2], 4, 64).expect("shape");
        assert_eq!(shape.elem_size, 1);
        assert_eq!(shape.cols, 8);
    }

    #[test]
    fn best_grid_rejects_out_of_bounds() {
        let bytes = vec![0u8; 16];
        assert!(best_grid(&bytes, 8, 64, &[1, 2], 4, 64).is_none());
    }

    #[test]
    fn smooth_axis_accepts_descending_and_constant() {
        // Malejąca oś (Denso) — map_detect.rs ją odrzucał; tu jest legalna.
        assert!(is_smooth_axis(&[6000, 5000, 4000, 3000, 2000, 1000]));
        assert!(is_smooth_axis(&[500, 500, 500, 500]));
        assert!(is_smooth_axis(&[800, 1120, 1440, 1760, 2080, 2400]));
        // Szum nie jest osią.
        assert!(!is_smooth_axis(&[100, 9000, 40, 22000, 3]));
    }

    #[test]
    fn glued_axes_recovered_exact() {
        // Układ [Y: 4][X: 6][dane 4x6] u16 LE — wzorzec EDC17 potwierdzony EXACT.
        let y_axis: Vec<i64> = vec![1000, 1500, 2000, 2500];
        let x_axis: Vec<i64> = vec![0, 10, 20, 30, 40, 50];
        let table = smooth_map(4, 6);
        let mut bytes = encode(&y_axis, 2, GridEndian::Little);
        bytes.extend(encode(&x_axis, 2, GridEndian::Little));
        let data_addr = bytes.len();
        bytes.extend(encode(&table, 2, GridEndian::Little));

        let glued = find_glued_axes(&bytes, data_addr, 4, 6, 2, GridEndian::Little).expect("glued");
        assert_eq!(glued.x_values, x_axis);
        assert_eq!(glued.y_values, y_axis);
        assert_eq!(glued.full_block_start, 0);
    }

    #[test]
    fn glued_axes_absent_on_smooth_data_without_axes() {
        // Gładkie dane bez osi przed mapą nie mogą dawać false-positive:
        // przed data_addr leży szum.
        let noise: Vec<i64> = vec![41234, 190, 60555, 3, 32000, 7, 59999, 123, 45000, 11];
        let table = smooth_map(4, 6);
        let mut bytes = encode(&noise, 2, GridEndian::Little);
        let data_addr = bytes.len();
        bytes.extend(encode(&table, 2, GridEndian::Little));
        assert!(find_glued_axes(&bytes, data_addr, 4, 6, 2, GridEndian::Little).is_none());
    }

    #[test]
    fn axis_runs_found_ascending_and_descending() {
        let jag: Vec<i64> = vec![41234, 190, 60555, 3, 32000, 7, 59999, 123];
        let asc: Vec<i64> = (0..16).map(|i| 800 + i * 320).collect();
        let desc: Vec<i64> = (0..12).map(|i| 6000 - i * 250).collect();
        let mut vals = jag.clone();
        let asc_word_off = vals.len();
        vals.extend(&asc);
        vals.extend(&jag);
        let desc_word_off = vals.len();
        vals.extend(&desc);
        vals.extend(&jag);
        let bytes = encode(&vals, 2, GridEndian::Little);

        let runs = find_axis_runs(&bytes, 0, bytes.len(), GridEndian::Little, 8, 64, 4.0);
        let near = |target: usize| {
            runs.iter()
                .any(|r| r.offset.abs_diff(target * 2) <= 4 && r.len >= 10)
        };
        assert!(near(asc_word_off), "brak osi rosnącej w {runs:?}");
        assert!(near(desc_word_off), "brak osi malejącej w {runs:?}");
        // Szum nie generuje długich regularnych runów.
        assert!(
            runs.iter().all(|r| r.len <= 20),
            "podejrzanie długi run: {runs:?}"
        );
    }

    #[test]
    fn coherence_breaks_at_map_boundary() {
        // Mapa 8x8, za nią blok o innej szerokości/charakterze.
        let table = smooth_map(8, 8);
        let mut bytes = encode(&table, 2, GridEndian::Little);
        let jagged: Vec<i64> = (0..64)
            .map(|i| if i % 2 == 0 { 100 } else { 51000 })
            .collect();
        bytes.extend(encode(&jagged, 2, GridEndian::Little));
        let result = coherence_break(&bytes, 0, 8, 8, 2, GridEndian::Little).expect("break");
        assert!(
            result.breaks,
            "at={} after={}",
            result.at_map, result.after_end
        );
    }
}
