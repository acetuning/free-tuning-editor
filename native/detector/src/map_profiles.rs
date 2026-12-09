use once_cell::sync::Lazy;
use serde::Deserialize;

#[derive(Debug, Clone)]
pub struct MapProfile {
    pub vendor_id: String,
    pub vendor_upper: String,
    pub aliases_upper: Vec<String>,
    pub shapes: Vec<(u16, u16)>,
    pub axis_x_label: Option<String>,
    pub axis_y_label: Option<String>,
}

#[derive(Debug, Clone)]
pub struct AxisLabels {
    pub x_label: Option<String>,
    pub y_label: Option<String>,
}

#[derive(Debug, Deserialize)]
struct RawProfile {
    vendor: RawVendor,
    map_rules: RawMapRules,
}

#[derive(Debug, Deserialize)]
struct RawVendor {
    id: String,
    aliases: Vec<String>,
}

#[derive(Debug, Deserialize)]
struct RawAxisUnit {
    semantic: String,
    unit: String,
}

#[derive(Debug, Deserialize)]
struct RawAxisUnits {
    x_axis: RawAxisUnit,
    y_axis: RawAxisUnit,
}

#[derive(Debug, Deserialize)]
struct RawMapRules {
    preferred_shapes: Vec<RawShape>,
    axis_units: Option<RawAxisUnits>,
}

#[derive(Debug, Deserialize)]
struct RawShape {
    rows: u16,
    cols: u16,
}

fn format_axis_label(semantic: &str, unit: &str) -> Option<String> {
    let mut s = semantic.trim().replace('_', " ");
    if s.is_empty() {
        s = "axis".to_string();
    }
    if let Some(first) = s.chars().next() {
        let rest = s.chars().skip(1).collect::<String>();
        s = format!("{}{}", first.to_ascii_uppercase(), rest);
    }
    let unit = unit.trim();
    if unit.is_empty() {
        return Some(s);
    }
    Some(format!("{} ({})", s, unit))
}

static PROFILES: Lazy<Vec<MapProfile>> = Lazy::new(|| {
    let raws = [
        include_str!("../data/map_profiles/bosch.json"),
        include_str!("../data/map_profiles/delphi.json"),
        include_str!("../data/map_profiles/denso.json"),
        include_str!("../data/map_profiles/siemens_continental.json"),
    ];

    let mut out = Vec::new();
    for raw in raws {
        match serde_json::from_str::<RawProfile>(raw) {
            Ok(p) => {
                let shapes = p
                    .map_rules
                    .preferred_shapes
                    .into_iter()
                    .map(|s| (s.rows, s.cols))
                    .collect::<Vec<_>>();
                if shapes.is_empty() {
                    continue;
                }
                let vendor_upper = p.vendor.id.to_ascii_uppercase();
                let aliases_upper = p
                    .vendor
                    .aliases
                    .into_iter()
                    .map(|a| a.to_ascii_uppercase())
                    .collect::<Vec<_>>();
                let axis_x_label = p
                    .map_rules
                    .axis_units
                    .as_ref()
                    .and_then(|u| format_axis_label(&u.x_axis.semantic, &u.x_axis.unit));
                let axis_y_label = p
                    .map_rules
                    .axis_units
                    .as_ref()
                    .and_then(|u| format_axis_label(&u.y_axis.semantic, &u.y_axis.unit));
                out.push(MapProfile {
                    vendor_id: p.vendor.id,
                    vendor_upper,
                    aliases_upper,
                    shapes,
                    axis_x_label,
                    axis_y_label,
                });
            }
            Err(e) => {
                eprintln!("[map_profiles] failed to parse profile: {e}");
            }
        }
    }
    out
});

fn profile_for_vendor_hint(vendor_hint: Option<&str>) -> Option<&'static MapProfile> {
    let hint = vendor_hint?.trim();
    if hint.is_empty() {
        return None;
    }
    let upper = hint.to_ascii_uppercase();
    for p in PROFILES.iter() {
        if upper.contains(&p.vendor_upper) || p.aliases_upper.iter().any(|a| upper.contains(a)) {
            return Some(p);
        }
    }
    None
}

pub fn shapes_for_vendor_hint(vendor_hint: Option<&str>) -> Option<Vec<(u16, u16)>> {
    let p = profile_for_vendor_hint(vendor_hint)?;
    Some(p.shapes.clone())
}

pub fn axis_labels_for_vendor_hint(vendor_hint: Option<&str>) -> Option<AxisLabels> {
    let p = profile_for_vendor_hint(vendor_hint)?;
    if p.axis_x_label.is_none() && p.axis_y_label.is_none() {
        return None;
    }
    Some(AxisLabels {
        x_label: p.axis_x_label.clone(),
        y_label: p.axis_y_label.clone(),
    })
}
