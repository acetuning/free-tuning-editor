//! Expose the semantic subset used by the local map editor. The upstream ASAP2
//! reader owns tokenization, nested grammar, file encodings and include files.
use a2lfile::{A2lObjectName, AxisDescr, ByteOrder, Deposit, ModCommon, Module, RecordLayout};
use serde_json::{json, Map, Value};
use std::path::Path;

fn order(v: Option<&ByteOrder>) -> Option<String> {
    v.map(|v| v.byte_order.to_string())
}
fn deposit(v: Option<&Deposit>) -> Option<String> {
    v.map(|v| v.mode.to_string())
}

fn axis(v: &AxisDescr) -> Value {
    json!({
        "kind": v.attribute.to_string(), "name": v.input_quantity, "conversion":v.conversion,
        "max":v.max_axis_points, "order":order(v.byte_order.as_ref()),
        "ref":v.axis_pts_ref.as_ref().map(|r| &r.axis_points),
        "unit": v.phys_unit.as_ref().map(|u| &u.unit), "deposit": deposit(v.deposit.as_ref()),
        "fixed_list": v.fix_axis_par_list.as_ref().map(|p| &p.axis_pts_value_list),
        "fixed_step": v.fix_axis_par_dist.as_ref().map(|p| (p.offset,p.distance,p.number_apo)),
        "fixed_power": v.fix_axis_par.as_ref().map(|p| (p.offset,p.shift,p.number_apo))
    })
}

// Alignment can be declared globally or locally on a particular layout.
macro_rules! alignments {
    ($obj:expr) => {{
        let a = $obj;
        json!({
            "UBYTE":a.alignment_byte.as_ref().map(|x|x.alignment_border),
            "UWORD":a.alignment_word.as_ref().map(|x|x.alignment_border),
            "ULONG":a.alignment_long.as_ref().map(|x|x.alignment_border),
            "A_UINT64":a.alignment_int64.as_ref().map(|x|x.alignment_border),
            "FLOAT32_IEEE":a.alignment_float32_ieee.as_ref().map(|x|x.alignment_border),
            "FLOAT64_IEEE":a.alignment_float64_ieee.as_ref().map(|x|x.alignment_border)
        })
    }}
}

fn layout(r: &RecordLayout) -> Value {
    let mut fields = Vec::new();
    if let Some(f) = &r.fnc_values {
        fields.push(json!([
            f.position,
            "value",
            f.datatype.to_string(),
            f.index_mode.to_string(),
            f.address_type.to_string()
        ]));
    }
    for (name, f) in [("x", &r.axis_pts_x), ("y", &r.axis_pts_y)] {
        if let Some(f) = f {
            fields.push(json!([
                f.position,
                name,
                f.datatype.to_string(),
                f.index_incr.to_string(),
                f.addressing.to_string()
            ]));
        }
    }
    for (name, f) in [("nx", &r.no_axis_pts_x), ("ny", &r.no_axis_pts_y)] {
        if let Some(f) = f {
            fields.push(json!([f.position, name, f.datatype.to_string()]));
        }
    }
    if let Some(f) = &r.identification {
        fields.push(json!([f.position, "reserved", f.datatype.to_string()]));
    }
    // Stored source addresses and discrete offsets occupy one typed slot apiece.
    // DIRECT axis/field values can be located without following these addresses.
    for f in [&r.src_addr_x, &r.src_addr_y].into_iter().flatten() {
        fields.push(json!([f.position, "reserved", f.datatype.to_string()]));
    }
    for f in &r.reserved {
        fields.push(json!([f.position, "reserved", format!("U{}", f.data_size)]));
    }
    // Position-dependent fields for uninterpreted deposit/rescale algorithms
    // must not be dropped: doing that moves the address of subsequent values.
    macro_rules! has_any {
        ($($field:ident),+) => { false $(|| r.$field.is_some())+ };
    }
    let unsupported = has_any!(
        axis_pts_z,
        axis_pts_4,
        axis_pts_5,
        axis_rescale_x,
        axis_rescale_y,
        axis_rescale_z,
        axis_rescale_4,
        axis_rescale_5,
        dist_op_x,
        dist_op_y,
        dist_op_z,
        dist_op_4,
        dist_op_5,
        fix_no_axis_pts_z,
        fix_no_axis_pts_4,
        fix_no_axis_pts_5,
        no_axis_pts_z,
        no_axis_pts_4,
        no_axis_pts_5,
        no_rescale_x,
        no_rescale_y,
        no_rescale_z,
        no_rescale_4,
        no_rescale_5,
        offset_x,
        offset_y,
        offset_z,
        offset_4,
        offset_5,
        rip_addr_w,
        rip_addr_x,
        rip_addr_y,
        rip_addr_z,
        rip_addr_4,
        rip_addr_5,
        src_addr_z,
        src_addr_4,
        src_addr_5,
        shift_op_x,
        shift_op_y,
        shift_op_z,
        shift_op_4,
        shift_op_5,
        static_address_offsets
    );
    json!({
        "fields":fields,"unsupported":unsupported,"alignment":alignments!(r),
        "static":r.static_record_layout.is_some(),
        "x_count":r.fix_no_axis_pts_x.as_ref().map(|p| p.number_of_axis_points),
        "y_count":r.fix_no_axis_pts_y.as_ref().map(|p| p.number_of_axis_points)
    })
}

fn module(m: &Module) -> Value {
    let mut layouts = Map::new();
    for r in &m.record_layout {
        layouts.insert(r.get_name().to_owned(), layout(r));
    }
    let mut conversions = Map::new();
    for c in &m.compu_method {
        conversions.insert(
            c.get_name().to_owned(),
            json!({
                "kind":c.conversion_type.to_string(), "unit":c.unit,
                "linear":c.coeffs_linear.as_ref().map(|v| (v.a,v.b)),
                "rational":c.coeffs.as_ref().map(|v| (v.a,v.b,v.c,v.d,v.e,v.f))
            }),
        );
    }
    let mut axes = Map::new();
    for a in &m.axis_pts {
        axes.insert(a.get_name().to_owned(),json!({
            "address":a.address, "max":a.max_axis_points, "layout":a.deposit_record,
            "conversion":a.conversion,"order":order(a.byte_order.as_ref()),"deposit":deposit(a.deposit.as_ref()),
            "extension":a.ecu_address_extension.as_ref().map(|v|v.extension).unwrap_or(0),
            "unit":a.phys_unit.as_ref().map(|u|&u.unit)
        }));
    }
    let maps: Vec<Value> = m.characteristic.iter().map(|c| json!({
        "name":c.get_name(), "description":c.long_identifier, "kind":c.characteristic_type.to_string(),
        "address":c.address, "layout":c.deposit, "conversion":c.conversion,
        "order":order(c.byte_order.as_ref()), "axes":c.axis_descr.iter().map(axis).collect::<Vec<_>>(),
        "matrix":c.matrix_dim.as_ref().map(|d|&d.dim_list), "number":c.number.as_ref().map(|n|n.number),
        "unit":c.phys_unit.as_ref().map(|u|&u.unit),
        "unsupported":c.bit_mask.is_some() || c.virtual_characteristic.is_some() || c.dependent_characteristic.is_some()
            || c.ecu_address_extension.as_ref().is_some_and(|v| v.extension != 0)
    })).collect();
    let common = m.mod_common.as_ref();
    json!({"name":m.get_name(),"order":order(common.and_then(|m|m.byte_order.as_ref())),
        "alignment":common.map(|c: &ModCommon| alignments!(c)),
        "deposit":deposit(common.and_then(|c|c.deposit.as_ref())),

        "layouts":layouts,"axes":axes,"conversions":conversions,"maps":maps})
}

pub fn read(path: &Path) -> anyhow::Result<Value> {
    let (a2l, warnings) = a2lfile::load(path, None, false)?;
    let modules: Vec<Value> = a2l.project.module.iter().map(module).collect();
    Ok(
        json!({"modules":modules,"warnings": warnings.iter().map(ToString::to_string).collect::<Vec<_>>()}),
    )
}
