use serde::{Deserialize, Serialize};

use crate::map_profiles;

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct InspectMapCandidate {
    pub start: u32,
    pub end: u32,
    pub len: u32,
    pub start_hex: String,
    pub end_hex: String,
    pub block_start: Option<u32>,
    pub block_end: Option<u32>,
    pub block_len: Option<u32>,
    pub block_start_hex: Option<String>,
    pub block_end_hex: Option<String>,
    pub rows: u16,
    pub cols: u16,
    pub word_size: u8,
    pub endian: String,
    pub layout: String,
    pub score: f32,
    pub shape_score: Option<f32>,
    pub axis_score: Option<f32>,
    pub table_score: Option<f32>,
    pub periodic_score: Option<f32>,
    pub boundary_score: Option<f32>,
    pub layout_variant: Option<String>,
    pub table_addr_confidence: Option<f32>,
    pub vendor_hint: Option<String>,
    pub data_area_idx: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub search_area: Option<(u32, u32)>,
    pub name: Option<String>,
    pub axis_x_addr: Option<u32>,
    pub axis_y_addr: Option<u32>,
    pub axis_x_len: Option<u16>,
    pub axis_y_len: Option<u16>,
    pub axis_x_label: Option<String>,
    pub axis_y_label: Option<String>,
    pub axis_x_scale: Option<f32>,
    pub axis_y_scale: Option<f32>,
    pub axis_confidence: Option<f32>,
    pub source: Option<String>,
    pub source_priority: Option<u32>,
    pub description: Option<String>,
    pub unit: Option<String>,
    pub value_factor: Option<f32>,
    pub value_min: Option<f32>,
    pub value_max: Option<f32>,
    // Pełna algebra wartości: phys = raw * value_factor + value_offset.
    // Option + serde(default) => stare bundle/cache deserializują się bez zmian.
    #[serde(default)]
    pub value_offset: Option<f32>,
    #[serde(default)]
    pub value_signed: Option<bool>,
    #[serde(default)]
    pub value_precision: Option<u8>,
    #[serde(default)]
    pub axis_x_offset: Option<f32>,
    #[serde(default)]
    pub axis_y_offset: Option<f32>,
    /// Reprezentacja komórek: None = całkowita (u8/u16/u32 wg word_size),
    /// Some("float32") = IEEE 754 (MD1/MG1). serde(default) => stare
    /// bundle/cache deserializują się bez zmian.
    #[serde(default)]
    pub value_format: Option<String>,
    #[serde(default)]
    pub column_major: bool,
    #[serde(default)]
    pub axis_x_type: Option<String>,
    #[serde(default)]
    pub axis_y_type: Option<String>,
}

#[derive(Copy, Clone)]
enum EndianKind {
    LoHi,
    HiLo,
}

impl EndianKind {
    fn label(self) -> &'static str {
        match self {
            Self::LoHi => "lohi",
            Self::HiLo => "hilo",
        }
    }
}

#[derive(Copy, Clone)]
enum AxisLayout {
    XThenY,
    YThenX,
}

impl AxisLayout {
    fn label(self) -> &'static str {
        match self {
            Self::XThenY => "x+y+table",
            Self::YThenX => "y+x+table",
        }
    }
}

fn fmt_hex(width: usize, value: u32) -> String {
    format!("{:0width$X}", value, width = width)
}

fn read_u16(bytes: &[u8], off: usize, endian: EndianKind) -> Option<u16> {
    if off + 1 >= bytes.len() {
        return None;
    }
    Some(match endian {
        EndianKind::LoHi => u16::from_le_bytes([bytes[off], bytes[off + 1]]),
        EndianKind::HiLo => u16::from_be_bytes([bytes[off], bytes[off + 1]]),
    })
}

fn read_axis(bytes: &[u8], off: usize, len: usize, endian: EndianKind) -> Option<Vec<u16>> {
    let mut out = Vec::with_capacity(len);
    for idx in 0..len {
        out.push(read_u16(bytes, off + idx * 2, endian)?);
    }
    Some(out)
}

fn axis_score(axis: &[u16]) -> f32 {
    if axis.len() < 4 {
        return 0.0;
    }

    let mut monotonic = 0usize;
    let mut unique = 0usize;
    let mut non_zero = 0usize;
    let mut range_min = u16::MAX;
    let mut range_max = u16::MIN;

    for win in axis.windows(2) {
        let a = win[0];
        let b = win[1];
        if b >= a {
            monotonic += 1;
        }
        if b != a {
            unique += 1;
        }
    }

    for &v in axis {
        if v != 0 {
            non_zero += 1;
        }
        range_min = range_min.min(v);
        range_max = range_max.max(v);
    }

    // A conventional breakpoint axis must keep its ordering. Random words
    // can otherwise score highly just by being distinct and nonzero.
    if monotonic != axis.len() - 1 || unique == 0 {
        return 0.0;
    }
    let mono_score = monotonic as f32 / (axis.len() - 1) as f32;
    let unique_score = unique as f32 / (axis.len() - 1) as f32;
    let non_zero_score = non_zero as f32 / axis.len() as f32;
    let range_score = if range_max > range_min { 1.0 } else { 0.0 };

    0.45 * mono_score + 0.25 * unique_score + 0.20 * non_zero_score + 0.10 * range_score
}

fn table_score(
    bytes: &[u8],
    off: usize,
    rows: usize,
    cols: usize,
    endian: EndianKind,
) -> Option<f32> {
    let mut total = 0usize;
    let mut smooth_hits = 0usize;
    let mut dynamic = 0usize;

    for r in 0..rows {
        let row_off = off + r * cols * 2;
        let row = read_axis(bytes, row_off, cols, endian)?;
        let row_min = *row.iter().min()?;
        let row_max = *row.iter().max()?;
        if row_max > row_min {
            dynamic += 1;
        }
        for win in row.windows(2) {
            let diff = (win[1] as i32 - win[0] as i32).abs() as u32;
            if diff <= 12_000 {
                smooth_hits += 1;
            }
            total += 1;
        }
    }

    let smooth_score = if total == 0 {
        0.0
    } else {
        smooth_hits as f32 / total as f32
    };
    let dynamic_score = dynamic as f32 / rows.max(1) as f32;
    Some(smooth_score * dynamic_score)
}

fn table_min_max(
    bytes: &[u8],
    off: usize,
    rows: usize,
    cols: usize,
    endian: EndianKind,
) -> Option<(u16, u16)> {
    let mut min_v = u16::MAX;
    let mut max_v = u16::MIN;
    for r in 0..rows {
        let row_off = off + r * cols * 2;
        let row = read_axis(bytes, row_off, cols, endian)?;
        for value in row {
            min_v = min_v.min(value);
            max_v = max_v.max(value);
        }
    }
    Some((min_v, max_v))
}

fn generic_candidate_name(
    start: u32,
    rows: u16,
    cols: u16,
    y_label: Option<&str>,
    x_label: Option<&str>,
) -> String {
    let x = x_label.unwrap_or("X");
    let y = y_label.unwrap_or("Y");
    if rows == 1 || cols == 1 {
        format!("Potential curve f({y},{x}) @0x{start:X}")
    } else {
        format!("Potential map f({y},{x}) @0x{start:X}")
    }
}

fn generic_candidate_description(
    rows: u16,
    cols: u16,
    layout: AxisLayout,
    endian: EndianKind,
    score: f32,
) -> String {
    format!(
        "Generic runtime candidate {}x{} | layout {} | endian {} | score {:.3}",
        rows,
        cols,
        layout.label(),
        endian.label(),
        score
    )
}

fn preferred_shapes(vendor_hint: Option<&str>) -> Vec<(u16, u16)> {
    if let Some(shapes) = map_profiles::shapes_for_vendor_hint(vendor_hint) {
        return shapes;
    }

    const GENERIC: &[(u16, u16)] = &[
        (16, 16),
        (16, 12),
        (12, 16),
        (10, 10),
        (10, 8),
        (8, 10),
        (12, 12),
        (20, 16),
    ];
    const BOSCH: &[(u16, u16)] = &[
        (16, 16),
        (16, 12),
        (12, 16),
        (20, 16),
        (16, 10),
        (10, 16),
        (20, 8),
        (12, 12),
    ];
    const DELPHI: &[(u16, u16)] = &[
        (16, 16),
        (20, 16),
        (16, 10),
        (10, 16),
        (12, 12),
        (10, 8),
        (8, 10),
    ];
    const SIEMENS_CONTINENTAL: &[(u16, u16)] = &[
        (16, 16),
        (16, 12),
        (12, 16),
        (10, 10),
        (8, 16),
        (16, 8),
        (12, 12),
    ];
    const DENSO: &[(u16, u16)] = &[
        (16, 16),
        (20, 20),
        (24, 16),
        (16, 24),
        (12, 12),
        (10, 8),
        (8, 10),
    ];

    match vendor_hint.unwrap_or_default() {
        v if v.contains("BOSCH") => BOSCH.to_vec(),
        v if v.contains("DELPHI") => DELPHI.to_vec(),
        v if v.contains("SIEMENS") || v.contains("CONTINENTAL") => SIEMENS_CONTINENTAL.to_vec(),
        v if v.contains("DENSO") => DENSO.to_vec(),
        _ => GENERIC.to_vec(),
    }
}

pub fn infer_vendor_hint(strings: &[String], ecu_build_hint: Option<&str>) -> Option<String> {
    #[derive(Default)]
    struct VendorScore {
        bosch: i32,
        delphi: i32,
        siemens: i32,
        denso: i32,
    }

    fn score_text(scores: &mut VendorScore, upper: &str, strong: i32, weak: i32) {
        if upper.contains("BOSCH") {
            scores.bosch += strong;
        }
        if upper.contains("DELPHI") {
            scores.delphi += strong;
        }
        if upper.contains("SIEMENS") || upper.contains("CONTINENTAL") {
            scores.siemens += strong;
        }
        if upper.contains("DENSO") {
            scores.denso += strong;
        }

        if upper.contains("DCM") || upper.contains("CRD") {
            scores.delphi += weak;
        }
        if upper.contains("SID") || upper.contains("SIM") {
            scores.siemens += weak;
        }
        if upper.contains("MEVD")
            || upper.contains("MG1")
            || upper.contains("MD1")
            || upper.contains("ME7")
        {
            scores.bosch += weak;
        }
        // EDC/MED są bardzo częste i nie mogą dominować nad jawnymi markerami.
        if upper.contains("EDC") || upper.contains("MED") {
            scores.bosch += 1;
        }
    }

    let mut scores = VendorScore::default();
    let build = ecu_build_hint.unwrap_or("").to_uppercase();
    if !build.is_empty() {
        score_text(&mut scores, &build, 6, 4);
    }

    for s in strings.iter().take(256) {
        let upper = s.to_uppercase();
        score_text(&mut scores, &upper, 3, 2);
    }

    let mut ranked = vec![
        ("BOSCH", scores.bosch),
        ("DELPHI", scores.delphi),
        ("SIEMENS", scores.siemens),
        ("DENSO", scores.denso),
    ];
    ranked.sort_by(|a, b| b.1.cmp(&a.1));

    let (best_vendor, best_score) = ranked[0];
    let second_score = ranked[1].1;
    if best_score <= 0 {
        return None;
    }
    // Przy remisie nie zgadujemy; wolimy brak hinta niż zły vendor.
    if best_score == second_score {
        return None;
    }
    Some(best_vendor.to_string())
}

#[cfg(test)]
mod tests {
    use super::infer_vendor_hint;

    #[test]
    fn vendor_hint_prefers_delphi_when_build_has_dcm_and_edc() {
        let strings: Vec<String> = vec![];
        assert_eq!(
            infer_vendor_hint(&strings, Some("EDC17_DCM3.7")),
            Some("DELPHI".to_string())
        );
    }

    #[test]
    fn vendor_hint_prefers_explicit_delphi_over_bosch_family_tokens() {
        let strings = vec![
            "random EDC17 token".to_string(),
            "ECU MANUFACTURER DELPHI".to_string(),
        ];
        assert_eq!(
            infer_vendor_hint(&strings, Some("EDC17C79")),
            Some("DELPHI".to_string())
        );
    }

    #[test]
    fn vendor_hint_returns_none_without_evidence() {
        let strings = vec!["foo".to_string(), "bar".to_string()];
        assert_eq!(infer_vendor_hint(&strings, None), None);
    }

    #[test]
    fn candidate_deserializes_legacy_json_without_value_algebra_fields() {
        // Stare bundle/cache nie mają pól value_offset/value_signed/value_precision/axis_*_offset.
        let legacy = r#"{
            "start": 16, "end": 31, "len": 16,
            "start_hex": "10", "end_hex": "1F",
            "block_start": null, "block_end": null, "block_len": null,
            "block_start_hex": null, "block_end_hex": null,
            "rows": 2, "cols": 4, "word_size": 2, "endian": "lohi",
            "layout": "x+y+table", "score": 0.9,
            "shape_score": null, "axis_score": null, "table_score": null,
            "periodic_score": null, "boundary_score": null,
            "layout_variant": null, "table_addr_confidence": null,
            "vendor_hint": null, "data_area_idx": 1, "name": null,
            "axis_x_addr": null, "axis_y_addr": null, "axis_x_len": null, "axis_y_len": null,
            "axis_x_label": null, "axis_y_label": null, "axis_x_scale": null, "axis_y_scale": null,
            "axis_confidence": null, "source": null, "source_priority": null,
            "description": null, "unit": null, "value_factor": null,
            "value_min": null, "value_max": null
        }"#;
        let candidate: super::InspectMapCandidate =
            serde_json::from_str(legacy).expect("legacy json deserializes");
        assert_eq!(candidate.value_offset, None);
        assert_eq!(candidate.value_signed, None);
        assert_eq!(candidate.value_precision, None);
        assert_eq!(candidate.axis_x_offset, None);
        assert_eq!(candidate.axis_y_offset, None);
        assert_eq!(candidate.value_format, None);
    }
}

pub fn detect_map_candidates(
    bytes: &[u8],
    data_areas: &[(u32, u32)],
    vendor_hint: Option<&str>,
    width: usize,
) -> Vec<InspectMapCandidate> {
    if bytes.len() < 96 || data_areas.is_empty() {
        return Vec::new();
    }

    let mut out: Vec<InspectMapCandidate> = Vec::new();
    let shapes = preferred_shapes(vendor_hint);
    let max_axis_words = shapes
        .iter()
        .map(|(r, c)| *r.max(c) as usize)
        .max()
        .unwrap_or(4);
    let vendors = vendor_hint.map(|s| s.to_string());
    let axis_labels = map_profiles::axis_labels_for_vendor_hint(vendor_hint);

    for (area_idx, &(area_start, area_end)) in data_areas.iter().enumerate() {
        if area_end <= area_start {
            continue;
        }

        let start = area_start as usize;
        let end = area_end as usize;
        let mut cursor = start;
        let mut skip_until = start;

        while cursor + 96 < end {
            if cursor < skip_until {
                cursor += 2;
                continue;
            }

            // Test the shared beginning once before decoding every possible
            // shape. All conventional shapes start with at least four words.
            let prefix = &bytes[cursor..cursor + 8];
            if prefix.chunks_exact(2).all(|word| word == &prefix[..2]) {
                let mut next = cursor + 8;
                while next + 1 < end && bytes[next..next + 2] == prefix[..2] {
                    next += 2;
                }
                let span = max_axis_words * 2;
                if next - cursor >= span {
                    cursor = next - span + 2;
                    continue;
                }
            }
            if ![EndianKind::LoHi, EndianKind::HiLo].iter().any(|&order| {
                (0..3).all(|i| read_u16(prefix, i * 2, order) <= read_u16(prefix, i * 2 + 2, order))
            }) {
                cursor += 2;
                continue;
            }

            let mut best_local: Option<InspectMapCandidate> = None;

            for &(rows, cols) in shapes.iter() {
                let rows = rows as usize;
                let cols = cols as usize;
                let axis_bytes = (rows + cols) * 2;
                let table_bytes = rows * cols * 2;
                let total = axis_bytes + table_bytes;
                if cursor + total > end {
                    continue;
                }

                for endian in [EndianKind::LoHi, EndianKind::HiLo] {
                    for layout in [AxisLayout::XThenY, AxisLayout::YThenX] {
                        let (x_off, y_off, table_off) = match layout {
                            AxisLayout::XThenY => (cursor, cursor + cols * 2, cursor + axis_bytes),
                            AxisLayout::YThenX => (cursor + rows * 2, cursor, cursor + axis_bytes),
                        };

                        let x_axis = match read_axis(bytes, x_off, cols, endian) {
                            Some(v) => v,
                            None => continue,
                        };
                        let y_axis = match read_axis(bytes, y_off, rows, endian) {
                            Some(v) => v,
                            None => continue,
                        };

                        let x_score = axis_score(&x_axis);
                        if x_score < 0.78 {
                            continue;
                        }
                        let y_score = axis_score(&y_axis);
                        if y_score < 0.78 {
                            continue;
                        }
                        let tbl_score = match table_score(bytes, table_off, rows, cols, endian) {
                            Some(v) => v,
                            None => continue,
                        };
                        if tbl_score < 0.58 {
                            continue;
                        }

                        let score = 0.30 * x_score + 0.30 * y_score + 0.40 * tbl_score;
                        if score < 0.72 {
                            continue;
                        }

                        let start_u32 = cursor as u32;
                        let end_u32 = (cursor + total - 1) as u32;
                        let x_label = axis_labels.as_ref().and_then(|a| a.x_label.clone());
                        let y_label = axis_labels.as_ref().and_then(|a| a.y_label.clone());
                        let table_stats = table_min_max(bytes, table_off, rows, cols, endian);
                        let candidate = InspectMapCandidate {
                            start: start_u32,
                            end: end_u32,
                            len: (end_u32 - start_u32 + 1),
                            start_hex: fmt_hex(width, start_u32),
                            end_hex: fmt_hex(width, end_u32),
                            block_start: None,
                            block_end: None,
                            block_len: None,
                            block_start_hex: None,
                            block_end_hex: None,
                            rows: rows as u16,
                            cols: cols as u16,
                            word_size: 2,
                            endian: endian.label().to_string(),
                            layout: layout.label().to_string(),
                            score,
                            shape_score: Some(1.0),
                            axis_score: Some((x_score + y_score) / 2.0),
                            table_score: Some(tbl_score),
                            periodic_score: None,
                            boundary_score: None,
                            layout_variant: Some("conventional_shape".to_string()),
                            table_addr_confidence: Some(score),
                            vendor_hint: vendors.clone(),
                            data_area_idx: (area_idx + 1) as u32,
                            name: Some(generic_candidate_name(
                                start_u32,
                                rows as u16,
                                cols as u16,
                                y_label.as_deref(),
                                x_label.as_deref(),
                            )),
                            axis_x_addr: Some(x_off as u32),
                            axis_y_addr: Some(y_off as u32),
                            axis_x_len: Some(cols as u16),
                            axis_y_len: Some(rows as u16),
                            axis_x_label: x_label,
                            axis_y_label: y_label,
                            axis_x_scale: None,
                            axis_y_scale: None,
                            axis_confidence: Some((x_score + y_score) / 2.0),
                            source: Some("conventional_shape".to_string()),
                            source_priority: Some(80),
                            description: Some(generic_candidate_description(
                                rows as u16,
                                cols as u16,
                                layout,
                                endian,
                                score,
                            )),
                            unit: None,
                            value_factor: None,
                            value_min: table_stats.map(|(min_v, _)| min_v as f32),
                            value_max: table_stats.map(|(_, max_v)| max_v as f32),
                            value_offset: None,
                            value_signed: None,
                            value_precision: None,
                            axis_x_offset: None,
                            axis_y_offset: None,
                            value_format: None,
                            ..Default::default()
                        };

                        match &best_local {
                            Some(prev) if prev.score >= candidate.score => {}
                            _ => best_local = Some(candidate),
                        }
                    }
                }
            }

            if let Some(found) = best_local {
                skip_until = found.end as usize;
                out.push(found);
            }

            cursor += 2;
        }
    }

    out.sort_by(|a, b| {
        b.score
            .total_cmp(&a.score)
            .then_with(|| a.start.cmp(&b.start))
    });

    let mut filtered = Vec::new();
    crate::map_detect_v2::append_candidates_nms(&mut filtered, out);
    filtered
}
