use crate::map_detect::InspectMapCandidate;
use crate::map_detect_v2::append_candidates_nms;
use std::collections::BTreeSet;

fn word(image: &[u8], at: usize) -> u16 {
    u16::from_be_bytes([image[at], image[at + 1]])
}

fn axis_quality(image: &[u8], at: usize, n: usize) -> Option<f32> {
    let first = word(image, at);
    let mut previous = first;
    let mut largest = 0;
    for i in 1..n {
        let next = word(image, at + 2 * i);
        if next <= previous {
            return None;
        }
        largest = largest.max(next - previous);
        previous = next;
    }
    let q = f32::from(previous - first) / ((n - 1) as f32 * f32::from(largest));
    (n < 5 || q >= 0.13).then_some(q)
}

#[derive(Clone, Copy)]
struct Record {
    start: usize,
    end: usize,
    cols: usize,
    rows: usize,
    q: f32,
}

// Two big-endian word counts, two unsigned word axes, signed word cells
// with the row varying fastest. Check one complete record before reading it.
// The shape and addresses are encoded directly, without a shape catalogue.
pub fn detect(image: &[u8], start: usize, end: usize) -> Vec<InspectMapCandidate> {
    let mut records = Vec::new();
    let mut curves = Vec::new();
    for header in (start + start % 2..end.saturating_sub(3)).step_by(2) {
        let cols = word(image, header) as usize;
        if !(2..=64).contains(&cols) {
            continue;
        }
        let curve_x = header + 2;
        let curve_end = curve_x + 4 * cols;
        if curve_end <= end {
            if let Some(q) = axis_quality(image, curve_x, cols) {
                curves.push(Record {
                    start: header,
                    end: curve_end,
                    cols,
                    rows: 1,
                    q,
                });
            }
        }
        let rows = word(image, header + 2) as usize;
        if !(2..=64).contains(&rows) {
            continue;
        }
        let x = header + 4;
        let y = x + 2 * cols;
        let data = y + 2 * rows;
        let record_end = data + 2 * rows * cols;
        if record_end > end {
            continue;
        }
        let Some(qx) = axis_quality(image, x, cols) else {
            continue;
        };
        let Some(qy) = axis_quality(image, y, rows) else {
            continue;
        };
        // A single uninterrupted ramp can masquerade as many consecutive
        // headers inside the ramp. Require a boundary at one of the vectors.
        if cols < rows && rows < word(image, x) as usize && word(image, y - 2) < word(image, y) {
            continue;
        }
        records.push(Record {
            start: header,
            end: record_end,
            cols,
            rows,
            q: (qx + qy) * 0.5,
        });
    }
    let starts: BTreeSet<_> = records.iter().chain(&curves).map(|r| r.start).collect();
    let ends: BTreeSet<_> = records.iter().chain(&curves).map(|r| r.end).collect();
    let mut proposals = Vec::new();
    for r in records.into_iter().chain(curves) {
        let after = starts.contains(&r.end);
        let before = ends.contains(&r.start);
        let adjacent = after || before;
        let is_curve = r.rows == 1;
        let x = r.start + if is_curve { 2 } else { 4 };
        let y = x + 2 * r.cols;
        let data = if is_curve { y } else { y + 2 * r.rows };
        if is_curve {
            // A count followed by a short run also occurs inside ordinary data
            // and other maps. Corroborate a curve by one complete neighboring
            // record, and short curves by two or by repeated identical axes.
            if !adjacent {
                continue;
            }
            if r.cols < 5 && !(before && after) {
                let signature = &image[r.start..y];
                let prev = r.start.checked_sub(r.end - r.start).filter(|p| *p >= start);
                let repeated = prev
                    .is_some_and(|p| image.get(p..p + signature.len()) == Some(signature))
                    || r.end + (r.end - r.start) <= end
                        && image.get(r.end..r.end + signature.len()) == Some(signature);
                if !repeated {
                    continue;
                }
            }
        }
        // Short monotone word vectors are common. Accept small records only
        // when they align with the complete boundary of another descriptor.
        if r.rows.max(r.cols) < 5 && !adjacent {
            continue;
        }
        let extent = ((r.rows * r.cols) as f32).ln().min(5.0) / 5.0;
        let score = 0.69 + 0.12 * r.q + 0.10 * extent + if adjacent { 0.07 } else { 0.0 };
        let boundary = if adjacent {
            " An adjacent counted record confirms the boundary."
        } else {
            ""
        };
        let count_kind = if is_curve {
            "A word count"
        } else {
            "Two word counts"
        };
        let description = format!(
            "{count_kind} at 0x{:X}, increasing 16-bit breakpoints and table at 0x{data:X}. \
             Signed cells and column-major order follow the inferred record format.{boundary}",
            r.start,
        );
        proposals.push(InspectMapCandidate {
            start: r.start as u32,
            end: (r.end - 1) as u32,
            len: (r.end - r.start) as u32,
            rows: r.rows as u16,
            cols: r.cols as u16,
            word_size: 2,
            endian: "hilo".into(),
            column_major: true,
            score,
            axis_x_addr: Some(x as u32),
            axis_x_type: Some("u16".into()),
            axis_y_addr: (!is_curve).then_some(y as u32),
            axis_y_type: (!is_curve).then(|| "u16".into()),
            value_signed: Some(true),
            layout: "big-endian word counts".into(),
            source: Some("word_counts".into()),
            description: Some(description),
            ..Default::default()
        });
    }
    proposals.sort_by(|a, b| {
        (a.rows == 1)
            .cmp(&(b.rows == 1))
            .then(b.score.total_cmp(&a.score))
            .then(a.start.cmp(&b.start))
    });
    let mut accepted = Vec::new();
    append_candidates_nms(&mut accepted, proposals);
    accepted
}
