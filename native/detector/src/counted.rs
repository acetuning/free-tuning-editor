use std::collections::BTreeSet;

use crate::map_detect::InspectMapCandidate;
use crate::map_detect_v2::append_candidates_nms;
use crate::map_grid::grid_incoherence;

#[derive(Clone, Copy)]
struct Encoding {
    width: usize,
    signed: bool,
}

impl Encoding {
    fn name(self) -> &'static str {
        match (self.width, self.signed) {
            (1, false) => "u8",
            (1, true) => "i8",
            (2, false) => "u16",
            _ => "i16",
        }
    }

    fn read(self, bytes: &[u8], offset: usize) -> i64 {
        match (self.width, self.signed) {
            (1, false) => bytes[offset] as i64,
            (1, true) => bytes[offset] as i8 as i64,
            (2, false) => u16::from_le_bytes([bytes[offset], bytes[offset + 1]]) as i64,
            _ => i16::from_le_bytes([bytes[offset], bytes[offset + 1]]) as i64,
        }
    }
}

#[derive(Clone, Copy)]
struct Breakpoints {
    offset: usize,
    encoding: Encoding,
    score: f64,
}

fn axis(bytes: &[u8], offset: usize, n: usize, width: usize) -> Option<Breakpoints> {
    if n < 2 || offset % width != 0 || offset.checked_add(n * width)? > bytes.len() {
        return None;
    }
    // A sign transition from negative to positive distinguishes signed breakpoints.
    // Where both encodings give identical spacing, leave the sign unasserted (unsigned).
    for signed in [false, true] {
        let encoding = Encoding { width, signed };
        let mut previous = encoding.read(bytes, offset);
        let mut total = 0i64;
        let mut largest = 0i64;
        for i in 1..n {
            let value = encoding.read(bytes, offset + i * width);
            let step = value - previous;
            if step <= 0 {
                total = 0;
                break;
            }
            previous = value;
            total += step;
            largest = largest.max(step);
        }
        if total == 0 {
            continue;
        }
        let regularity = total as f64 / ((n - 1) as f64 * largest as f64);
        if n >= 4 && regularity < 0.18 {
            continue;
        }
        return Some(Breakpoints {
            offset,
            encoding,
            score: regularity,
        });
    }
    None
}

fn aligned(bytes: &[u8], offset: usize, width: usize) -> Option<usize> {
    if width == 2 && offset % 2 != 0 {
        if bytes.get(offset) != Some(&0) {
            return None;
        }
        return Some(offset + 1);
    }
    Some(offset)
}

#[derive(Clone, Copy)]
struct Table {
    offset: usize,
    encoding: Encoding,
    score: f64,
}

fn best_table(bytes: &[u8], after_axes: usize, rows: usize, cols: usize) -> Option<Table> {
    let count = rows * cols;
    let mut best: Option<Table> = None;
    let mut values = Vec::with_capacity(count);
    for width in [1, 2] {
        let Some(offset) = aligned(bytes, after_axes, width) else {
            continue;
        };
        if offset + count * width > bytes.len() {
            continue;
        }
        for signed in [false, true] {
            let encoding = Encoding { width, signed };
            values.clear();
            values.extend((0..count).map(|i| encoding.read(bytes, offset + i * width)));
            let lo = *values.iter().min()?;
            let hi = *values.iter().max()?;
            if hi == lo {
                continue;
            }
            let roughness = if rows == 1 {
                let variation: i64 = values.windows(2).map(|w| (w[1] - w[0]).abs()).sum();
                variation as f64 / ((cols - 1) as f64 * (hi - lo) as f64)
            } else {
                // Stored with the row index varying fastest (column major).
                grid_incoherence(&values, rows)
            };
            if !roughness.is_finite() || roughness > 0.78 {
                continue;
            }
            // A mostly repeated value in a tiny range is often padding or a byte
            // stream in which half the bytes are zero (a word table decoded as bytes).
            let near_blank = values.iter().filter(|&&v| v == 0 || v == -1).count();
            let blank_penalty = 0.28 * near_blank as f64 / count as f64;
            let score = 1.0 - roughness - blank_penalty;
            if best.is_none_or(|b| score > b.score + 0.012) {
                best = Some(Table {
                    offset,
                    encoding,
                    score,
                });
            }
        }
    }
    best
}

// Two to five breakpoints alone occur routinely in machine code. A second
// copy of the exact count and breakpoint vector at the predicted end of the
// payload independently fixes its length. An identical short periodic pattern
// also fits many arbitrary partitions. For two/three-point curves, require a
// changed cell in a sibling while all breakpoint bytes stay identical.
fn repeated_short_records(
    bytes: &[u8],
    start: usize,
    header: usize,
    rows: usize,
    cols: usize,
    x: Breakpoints,
    y: Option<Breakpoints>,
    after_axes: usize,
    out: &mut Vec<InspectMapCandidate>,
) {
    let signature = &bytes[header..after_axes];
    for width in [1, 2] {
        let Some(offset) = aligned(bytes, after_axes, width) else {
            continue;
        };
        let record_len = offset - header + rows * cols * width;
        if header + record_len > bytes.len() {
            continue;
        }
        let aligned_record =
            x.encoding.width == 2 || y.is_some_and(|axis| axis.encoding.width == 2) || width == 2;
        let matches = |at: usize| {
            at >= start
                && at + record_len <= bytes.len()
                && (!aligned_record || at % 2 == header % 2)
                && bytes.get(at..at + signature.len()) == Some(signature)
        };
        let min_records = if rows == 1 && cols == 2 { 3 } else { 2 };
        let needs_different_cells = rows == 1 && cols <= 3;
        let mut count = 0;
        for pad in [0, 1] {
            let step = record_len + pad;
            let valid_pad = |base: usize| {
                pad == 0 || (base + record_len) % 2 == 1 && bytes.get(base + record_len) == Some(&0)
            };
            let mut first = header;
            let mut last = header;
            for _ in 0..2 {
                if valid_pad(last) && matches(last + step) {
                    last += step;
                }
                if first >= step && valid_pad(first - step) && matches(first - step) {
                    first -= step;
                }
            }
            let data_delta = offset - header;
            let varies = || {
                (first..=last).step_by(step).any(|p| {
                    bytes[p + data_delta..p + record_len] != bytes[offset..header + record_len]
                })
            };
            if !needs_different_cells || varies() {
                count = count.max(1 + (last - first) / step);
            }
        }
        if count < min_records {
            continue;
        }
        let signed = best_table(bytes, after_axes, rows, cols)
            .filter(|t| t.encoding.width == width)
            .is_some_and(|t| t.encoding.signed);
        let table = Table {
            offset,
            encoding: Encoding { width, signed },
            score: 0.8,
        };
        let mut c = propose(header, rows, cols, x, y, table);
        c.layout = "repeated counted axes".into();
        c.source = Some("counted_repeat".into());
        c.score = (c.score + 0.05).min(0.99);
        c.description = Some(format!("The same count and breakpoints recur at the predicted record boundary ({count} consecutive records). Inferred {}-bit cells.", width * 8));
        out.push(c);
    }
}

fn propose(
    header: usize,
    rows: usize,
    cols: usize,
    x: Breakpoints,
    y: Option<Breakpoints>,
    table: Table,
) -> InspectMapCandidate {
    let end = table.offset + rows * cols * table.encoding.width;
    let axis_score = y.map_or(x.score, |yy| (x.score + yy.score) / 2.0);
    let extent_score = ((rows * cols) as f64).ln().min(5.0) / 5.0;
    let evidence = if y.is_some() { 0.54 } else { 0.45 };
    let score = (evidence + 0.15 * axis_score + 0.19 * table.score + 0.10 * extent_score).min(0.99);
    let kind = if y.is_some() { "surface" } else { "curve" };
    InspectMapCandidate {
        start: header as u32, end: (end-1) as u32, len: (end-header) as u32,
        rows: rows as u16, cols: cols as u16, word_size: table.encoding.width as u8,
        endian: "lohi".into(), column_major: true, score: score as f32,
        axis_x_addr: Some(x.offset as u32), axis_x_type: Some(x.encoding.name().into()),
        axis_y_addr: y.map(|a| a.offset as u32), axis_y_type: y.map(|a| a.encoding.name().into()),
        value_signed: Some(table.encoding.signed),
        layout: "counted axes".into(), source: Some("counted_axes".into()),
        description: Some(format!(
            "Counted {kind} · {cols} × {rows} at header 0x{header:X} · little-endian, column-major. Axis and cell encodings inferred; verify against a definition."
        )),
        ..Default::default()
    }
}

pub fn detect(image: &[u8], start: usize, end: usize) -> Vec<InspectMapCandidate> {
    let bytes = &image[..end];
    let mut surfaces = Vec::new();
    let mut curves = Vec::new();
    for header in start..end.saturating_sub(2) {
        let cols = bytes[header] as usize;
        if !(2..=64).contains(&cols) {
            continue;
        }
        let rows = bytes[header + 1] as usize;
        if (2..=64).contains(&rows) {
            for x_width in [1, 2] {
                let x_off = header + 2;
                let Some(x) = axis(bytes, x_off, cols, x_width) else {
                    continue;
                };
                for y_width in [1, 2] {
                    let Some(y_off) = aligned(bytes, x_off + cols * x_width, y_width) else {
                        continue;
                    };
                    let Some(y) = axis(bytes, y_off, rows, y_width) else {
                        continue;
                    };
                    let after_axes = y_off + rows * y_width;
                    if rows * cols < 24 || rows.max(cols) < 5 {
                        repeated_short_records(
                            bytes,
                            start,
                            header,
                            rows,
                            cols,
                            x,
                            Some(y),
                            after_axes,
                            &mut surfaces,
                        );
                    } else if let Some(table) = best_table(bytes, after_axes, rows, cols) {
                        surfaces.push(propose(header, rows, cols, x, Some(y), table));
                    }
                }
            }
        }
        // Short single-axis sequences frequently occur in ordinary bytecode.
        // Six or more strictly increasing breakpoints provide independent evidence.
        for width in [1, 2] {
            if width == 2 && (header % 2 != 0 || bytes[header + 1] != 0) {
                continue;
            }
            let x_off = header + width;
            let Some(x) = axis(bytes, x_off, cols, width) else {
                continue;
            };
            let after_axes = x_off + cols * width;
            if cols < 6 {
                repeated_short_records(
                    bytes,
                    start,
                    header,
                    1,
                    cols,
                    x,
                    None,
                    after_axes,
                    &mut curves,
                );
            } else if let Some(table) = best_table(bytes, after_axes, 1, cols) {
                curves.push(propose(header, 1, cols, x, None, table));
            }
        }
    }
    // Six or seven monotone bytes can occur by chance. Keep short curves only
    // when an independently decoded record meets one of their record boundaries.
    // The single optional zero on the boundary is word alignment padding.
    let starts: BTreeSet<_> = surfaces
        .iter()
        .chain(&curves)
        .map(|c| c.start as usize)
        .collect();
    let ends: BTreeSet<_> = surfaces
        .iter()
        .chain(&curves)
        .map(|c| c.end as usize + 1)
        .collect();
    curves.retain(|c| {
        let start = c.start as usize;
        let end = c.end as usize + 1;
        c.cols >= 8
            || c.source.as_deref() == Some("counted_repeat")
            || starts.contains(&end)
            || ends.contains(&start)
            || (bytes.get(end) == Some(&0) && starts.contains(&(end + 1)))
            || (start > 0 && bytes[start - 1] == 0 && ends.contains(&(start - 1)))
    });
    // A two-axis descriptor provides stronger structural evidence than a curve that
    // happens to start inside its header, breakpoints or payload.
    let mut kept = Vec::new();
    for set in [&mut surfaces, &mut curves] {
        set.sort_by(|a, b| {
            b.score
                .total_cmp(&a.score)
                .then_with(|| a.start.cmp(&b.start))
        });
        append_candidates_nms(&mut kept, std::mem::take(set));
    }
    kept
}
