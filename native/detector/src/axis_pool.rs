//! Pula osi współdzielonych + tablice wskaźników — źródła osi SPOZA bloku mapy.
//!
//! Shared breakpoint vectors are paired by length, locality and pointer evidence.
//! The pool excludes the data area of a candidate table to avoid confusing
//! monotone values within a row with an independently stored breakpoint axis.

use std::collections::BTreeMap;

use crate::map_grid::{decode_block, AxisRun, GridEndian};

/// Wektor o zakresie < 8 = padding/śmieć, nie oś (wzorzec: _MIN_ZAKRES).
const MIN_AXIS_RANGE: i64 = 8;
/// Odległość, przy której punktacja lokalności spada o połowę (64 KB).
const DIST_HALF_LIFE: f64 = 65536.0;
/// Bonus za sąsiedztwo celu tablicy wskaźników (osie POINTER leżą w blokach,
/// w które celują flash-pointery — recon 5).
const POINTER_NEIGHBORHOOD: usize = 512;
const POINTER_BONUS: f32 = 0.2;
/// Maksymalna łączna liczba celów wskaźników trzymana do boostu.
const MAX_POINTER_TARGETS: usize = 50_000;

struct PoolAxis {
    offset: usize,
    endian: GridEndian,
    credibility: f32,
}

pub struct PoolMatch {
    pub offset: usize,
    pub len: usize,
    /// Oś wycięta z dłuższego ciągu (prefiks/sufiks) — połowa punktów długości.
    pub fragment: bool,
    pub score: f32,
}

pub struct AxisPool<'a> {
    bytes: &'a [u8],
    axes: Vec<PoolAxis>,
    by_len: BTreeMap<usize, Vec<usize>>,
    /// Cele flash-pointerów (offsety plikowe, posortowane) do bonusu lokalności.
    pointer_targets: Vec<usize>,
}

/// Skleja regiony w posortowaną, rozłączną listę — warunek wstępny
/// binarnego overlaps_sorted.
pub fn coalesce_regions(mut regions: Vec<(usize, usize)>) -> Vec<(usize, usize)> {
    regions.sort_unstable();
    let mut out: Vec<(usize, usize)> = Vec::with_capacity(regions.len());
    for (s, e) in regions {
        match out.last_mut() {
            Some(last) if s <= last.1 => last.1 = last.1.max(e),
            _ => out.push((s, e)),
        }
    }
    out
}

/// Test nachodzenia w O(log n) po posortowanych rozłącznych regionach —
/// liniowy skan robił z 5M runów x 10k regionów dziesiątki sekund CPU.
fn overlaps_sorted(start: usize, end: usize, regions: &[(usize, usize)]) -> bool {
    let i = regions.partition_point(|&(_, e)| e <= start);
    regions.get(i).map_or(false, |&(s, _)| s < end)
}

impl<'a> AxisPool<'a> {
    /// Buduje pulę z runów już znalezionych przez find_axis_runs (bez drugiego
    /// skanu pliku). Filtr zakresu odsiewa padding o "regularnym kroku 0";
    /// `data_regions` (regiony danych już zaakceptowanych map) wycina wiersze
    /// map — gładkie wiersze są runami i lokalnością wygrywały z prawdziwymi
    /// osiami (klasa buga wzorca os_matcher rozszerzona o mapy sąsiednie).
    /// `data_regions` MUSI być posortowane i rozłączne (coalesce_regions).
    pub fn from_runs(
        bytes: &'a [u8],
        runs: &[AxisRun],
        pointer_targets: Vec<usize>,
        data_regions: &[(usize, usize)],
    ) -> Self {
        let mut axes = Vec::new();
        let mut by_len: BTreeMap<usize, Vec<usize>> = BTreeMap::new();
        for run in runs {
            if overlaps_sorted(run.offset, run.offset + run.len * 2, data_regions) {
                continue;
            }
            let Some(values) = decode_block(bytes, run.offset, run.len, 2, run.endian) else {
                continue;
            };
            let min = values.iter().min().copied().unwrap_or(0);
            let max = values.iter().max().copied().unwrap_or(0);
            if max - min < MIN_AXIS_RANGE {
                continue;
            }
            by_len.entry(run.len).or_default().push(axes.len());
            axes.push(PoolAxis {
                offset: run.offset,
                endian: run.endian,
                credibility: range_credibility(&values),
            });
        }
        Self {
            bytes,
            axes,
            by_len,
            pointer_targets,
        }
    }

    pub fn is_empty(&self) -> bool {
        self.axes.is_empty()
    }

    fn near_pointer_target(&self, offset: usize) -> bool {
        let i = self.pointer_targets.partition_point(|&t| t < offset);
        let before = i.checked_sub(1).map(|j| offset - self.pointer_targets[j]);
        let after = self.pointer_targets.get(i).map(|&t| t - offset);
        before.map_or(false, |d| d <= POINTER_NEIGHBORHOOD)
            || after.map_or(false, |d| d <= POINTER_NEIGHBORHOOD)
    }

    /// Najlepsza oś o `len` pozycjach dla tabeli pod `data_off`.
    /// Punktacja jak WinOLS: długość (twardy filtr, fragment = połowa) +
    /// wiarygodność zakresu + lokalność względem tabeli (+ bonus pointer).
    /// `excluded_regions` (POSORTOWANE, rozłączne — binary search) = regiony
    /// danych znanych map; `extra_regions` (mała lista, liniowo) = regiony
    /// doklejane w trakcie łańcucha — FIX wzorca: wewnętrzne rampy map nie
    /// mogą być osiami. `exclude` = offsety już zajęte (Y != instancja X).
    pub fn match_axis(
        &self,
        len: usize,
        data_off: usize,
        excluded_regions: &[(usize, usize)],
        extra_regions: &[(usize, usize)],
        exclude: &[usize],
    ) -> Option<PoolMatch> {
        if len < 2 {
            return None;
        }
        let allowed = |a: &PoolAxis, alen: usize| -> bool {
            let a_end = a.offset + alen * 2;
            !overlaps_sorted(a.offset, a_end, excluded_regions)
                && !extra_regions
                    .iter()
                    .any(|&(s, e)| a.offset < e && s < a_end)
                && !exclude.contains(&a.offset)
        };
        // Tylko okno najbliższych offsetem kandydatów: lokalność dominuje
        // punktację (dalszy wygrywa najwyżej w promieniu ~150 KB), a gęsta
        // pula równych ramp (sawtooth 8 MB) ma 260k kopii — pełny skan
        // robił z łańcuchów sióstr 17 s CPU.
        const NEAREST_WINDOW: usize = 64;
        let mut candidates: Vec<(usize, f32, bool)> = Vec::new();
        if let Some(idxs) = self.by_len.get(&len) {
            // idxs rosną offsetami (kolejność runów = kolejność w pliku).
            let pos = idxs.partition_point(|&i| self.axes[i].offset < data_off);
            let lo = pos.saturating_sub(NEAREST_WINDOW);
            let hi = (pos + NEAREST_WINDOW).min(idxs.len());
            candidates.extend(
                idxs[lo..hi]
                    .iter()
                    .map(|&i| &self.axes[i])
                    .filter(|a| allowed(a, len))
                    .map(|a| (a.offset, a.credibility, false)),
            );
        }
        if candidates.is_empty() {
            // Fragment dłuższego ciągu — wyjątek, nie reguła (wzorzec).
            // Twardy sufit liczności trzyma koszt na gęstych pulach.
            'fragments: for (&alen, idxs) in &self.by_len {
                if alen <= len {
                    continue;
                }
                let nearest = idxs.partition_point(|&i| self.axes[i].offset < data_off);
                let lo = nearest.saturating_sub(NEAREST_WINDOW);
                let hi = (nearest + NEAREST_WINDOW).min(idxs.len());
                for &i in &idxs[lo..hi] {
                    if candidates.len() >= 2 * NEAREST_WINDOW {
                        break 'fragments;
                    }
                    let a = &self.axes[i];
                    if !allowed(a, alen) {
                        continue;
                    }
                    let values = decode_block(self.bytes, a.offset, alen, 2, a.endian)?;
                    candidates.push((a.offset, range_credibility(&values[..len]), true));
                    let suffix_off = a.offset + (alen - len) * 2;
                    if !exclude.contains(&suffix_off) {
                        candidates.push((
                            suffix_off,
                            range_credibility(&values[alen - len..]),
                            true,
                        ));
                    }
                }
            }
        }
        let mut best: Option<PoolMatch> = None;
        for (offset, credibility, fragment) in candidates {
            let dist = offset.abs_diff(data_off) as f64;
            let mut score = if fragment { 0.5 } else { 1.0 }
                + 0.5 * credibility
                + (1.0 / (1.0 + dist / DIST_HALF_LIFE)) as f32;
            if self.near_pointer_target(offset) {
                score += POINTER_BONUS;
            }
            if best.as_ref().map_or(true, |b| score > b.score) {
                best = Some(PoolMatch {
                    offset,
                    len,
                    fragment,
                    score,
                });
            }
        }
        best
    }
}

/// Punktacja [0,1]: czy wektor wygląda jak oś fizyczna. Nisko zaczyna
/// (breakpointy od 0/małych), nie dotyka sufitu u16 (rampy danych często
/// kończą na 0xFFFF), krok regularny. Zgrubna — składnik punktacji.
fn range_credibility(values: &[i64]) -> f32 {
    let mut score = 0.0;
    if values.iter().min().copied().unwrap_or(0) <= 1024 {
        score += 0.4;
    }
    if values.iter().max().copied().unwrap_or(0) < 0xFF00 {
        score += 0.3;
    }
    let mut total = 0;
    let mut largest = 0;
    let mut count = 0;
    for pair in values.windows(2) {
        let step = (pair[1] - pair[0]).abs();
        if step != 0 {
            total += step;
            count += 1;
            largest = largest.max(step);
        }
    }
    if count > 0 && largest * count <= 2 * total {
        score += 0.3;
    }
    score
}

/// Baza flash z reset vectora (pierwszy uint32 LE). EDC17/TriCore: 0x80000000.
/// None dla obrazów bez sensownej bazy (PowerPC/BE ma inny mechanizm — poza
/// zakresem tego portu, wzorzec kalibrowany na TriCore).
pub fn detect_flash_base(bytes: &[u8]) -> Option<u32> {
    if bytes.len() < 4 {
        return None;
    }
    let v = u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]);
    let base = v & 0xFFF0_0000;
    (base >= 0x8000_0000).then_some(base)
}

#[derive(Debug, Clone)]
pub struct PointerTable {
    pub offset: usize,
    pub count: usize,
    pub base: u32,
}

/// Tablice wskaźników: ciągi >= min_run kolejnych uint32 LE będących
/// flash-pointerami w [base, base+len). Sortowane malejąco po liczności.
pub fn find_pointer_tables(bytes: &[u8], base: u32, min_run: usize) -> Vec<PointerTable> {
    let n = bytes.len() / 4;
    let lo = base as u64;
    let hi = lo + bytes.len() as u64;
    let word = |i: usize| -> u64 {
        u32::from_le_bytes([
            bytes[i * 4],
            bytes[i * 4 + 1],
            bytes[i * 4 + 2],
            bytes[i * 4 + 3],
        ]) as u64
    };
    let mut tables = Vec::new();
    let mut i = 0usize;
    while i < n {
        if !(lo..hi).contains(&word(i)) {
            i += 1;
            continue;
        }
        let start = i;
        while i < n && (lo..hi).contains(&word(i)) {
            i += 1;
        }
        let run = i - start;
        if run >= min_run {
            tables.push(PointerTable {
                offset: start * 4,
                count: run,
                base,
            });
        }
    }
    tables.sort_by_key(|t| std::cmp::Reverse(t.count));
    tables
}

/// Cele wszystkich wskaźników z tablic jako offsety plikowe (posortowane,
/// z sufitem liczności) — prior lokalizacji osi dla puli.
pub fn pointer_targets(bytes: &[u8], tables: &[PointerTable]) -> Vec<usize> {
    let mut targets = Vec::new();
    for t in tables {
        for k in 0..t.count {
            if targets.len() >= MAX_POINTER_TARGETS {
                break;
            }
            let p = t.offset + k * 4;
            let v = u32::from_le_bytes([bytes[p], bytes[p + 1], bytes[p + 2], bytes[p + 3]]);
            targets.push((v - t.base) as usize);
        }
    }
    targets.sort_unstable();
    targets.dedup();
    targets
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::map_grid::find_axis_runs;

    fn le_words(vals: &[i64]) -> Vec<u8> {
        vals.iter()
            .flat_map(|&v| (v as u16).to_le_bytes())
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

    fn pool_from(bytes: &[u8], targets: Vec<usize>) -> AxisPool<'_> {
        let runs = find_axis_runs(bytes, 0, bytes.len(), GridEndian::Little, 4, 64, 4.0);
        AxisPool::from_runs(bytes, &runs, targets, &[])
    }

    #[test]
    fn exact_length_nearest_wins() {
        // Dwie kopie tej samej osi 12: bliższa tabeli musi wygrać.
        let axis: Vec<i64> = (0..12).map(|i| 800 + i * 320).collect();
        let mut vals = axis.clone();
        vals.extend(jagged(40));
        let far_copy_words = vals.len();
        vals.extend(&axis);
        vals.extend(jagged(400));
        let bytes = le_words(&vals);
        let data_off = bytes.len() - 100;

        let pool = pool_from(&bytes, Vec::new());
        let m = pool
            .match_axis(12, data_off, &[], &[(data_off, data_off + 64)], &[])
            .expect("match");
        assert_eq!(m.offset, far_copy_words * 2, "blizsza kopia ma wygrac");
        assert!(!m.fragment);
    }

    #[test]
    fn candidate_inside_table_region_excluded() {
        // FIX wzorca: rampa WEWNĄTRZ danych tabeli nie może być jej osią,
        // nawet gdy lokalnością bije wszystko.
        let axis: Vec<i64> = (0..10).map(|i| 500 + i * 200).collect();
        let mut vals = axis.clone(); // pula: legalna oś na początku
        vals.extend(jagged(100));
        let table_words = vals.len();
        vals.extend((0..10).map(|i| 3000 + i * 150)); // rampa w danych tabeli
        vals.extend(jagged(20));
        let bytes = le_words(&vals);
        let (data_off, data_end) = (table_words * 2, table_words * 2 + 10 * 2);

        let pool = pool_from(&bytes, Vec::new());
        let m = pool
            .match_axis(10, data_off, &[(data_off, data_end)], &[], &[])
            .expect("match");
        assert_eq!(m.offset, 0, "oś spoza regionu danych, nie wewnętrzna rampa");
    }

    #[test]
    fn fragment_fallback_when_no_exact_length() {
        let long_axis: Vec<i64> = (0..20).map(|i| 400 + i * 250).collect();
        let mut vals = long_axis.clone();
        vals.extend(jagged(60));
        let bytes = le_words(&vals);

        let pool = pool_from(&bytes, Vec::new());
        let m = pool
            .match_axis(9, 200, &[(200, 260)], &[], &[])
            .expect("fragment");
        assert!(m.fragment);
        assert_eq!(m.len, 9);
    }

    #[test]
    fn pointer_target_bonus_breaks_tie() {
        // Dwie kopie osi w tej samej odległości od tabeli — wygrywa ta przy
        // celu wskaźnika.
        // Odstępy > POINTER_NEIGHBORHOOD, żeby bonus dotyczył TYLKO drugiej kopii.
        let axis: Vec<i64> = (0..8).map(|i| 600 + i * 300).collect();
        let mut vals = axis.clone();
        vals.extend(jagged(400));
        let mid = vals.len(); // words 408: data_off=816 B, kopie w dist 816 B obie
        vals.extend(jagged(408));
        let second_words = vals.len();
        vals.extend(&axis);
        let bytes = le_words(&vals);
        let data_off = mid * 2;
        assert_eq!(
            second_words * 2 - data_off,
            data_off,
            "test wymaga symetrii"
        );

        let pool = pool_from(&bytes, vec![second_words * 2]);
        let m = pool
            .match_axis(8, data_off, &[(data_off, data_off + 32)], &[], &[])
            .expect("match");
        assert_eq!(
            m.offset,
            second_words * 2,
            "bonus pointer ma rozstrzygnac remis"
        );
    }

    #[test]
    fn flash_base_and_pointer_tables_found() {
        // Obraz 1 MB: reset vector 0x80000198, tablica 12 wskaźników @0x400.
        let mut bytes = vec![0u8; 0x100000];
        bytes[..4].copy_from_slice(&0x8000_0198u32.to_le_bytes());
        for k in 0..12u32 {
            let ptr = 0x8006_0000u32 + k * 0x40;
            bytes[0x400 + (k as usize) * 4..0x400 + (k as usize) * 4 + 4]
                .copy_from_slice(&ptr.to_le_bytes());
        }
        let base = detect_flash_base(&bytes).expect("base");
        assert_eq!(base, 0x8000_0000);
        let tables = find_pointer_tables(&bytes, base, 8);
        assert!(
            tables.iter().any(|t| t.offset == 0x400 && t.count >= 12),
            "brak tablicy @0x400: {tables:?}"
        );
        let targets = pointer_targets(&bytes, &tables);
        assert!(targets.contains(&0x60000), "cel 0x60000 nie odtworzony");
    }

    #[test]
    fn no_base_no_tables() {
        let bytes = vec![0u8; 0x1000];
        assert_eq!(detect_flash_base(&bytes), None);
    }
}
