//! Named-map extraction from WinOLS `.ols` project files.
//!
//! WinOLS embeds a DAMOS/DDS description of every calibration map (Kennfeld) in the
//! project container: name, description, absolute ROM address, dimensions, cell type,
//! scaling and axes. The separate image reader reads the firmware
//! images; this module reads the map records so they can be shown in the editor map tree
//! straight from a `.ols`, without a Map Search pass.
//!
//! The wire format is a Microsoft MFC `CArchive` blob gated by a `format_version` in the
//! 24-byte header. This is a faithful port of the field walk from the public-domain
//! reference parser `jinglinsen/ols-parser` (license 0BSD).

const MAGIC_VAL: u32 = 0x0000_000B;
const SIG: &[u8; 11] = b"WinOLS File";
const HDR_SIZE: usize = 24;

const M1: u32 = 0x4200_7899;
const M3: u32 = 0x9872_8833;
const POSTZIP_HDR: u32 = 0x9863_8811;
const SENTINEL_A: u32 = 0xFADE_CAFE;
const SENTINEL_B: u32 = 0xCAFE_AFFE;

const DESC_PRE_OFF: usize = 20;
const PROJ_SLOT_LEN: usize = 18;
const MAX_SEG_SIZE: u32 = 16 * 1024 * 1024;
const MODERN_FMT_MIN: u32 = 200;

const DIM_A276_MAX: u32 = 0x4000;
const DIM_A396_MAX: u32 = 0x400;
const DIM_A400_MAX: u32 = 0x1F400;

#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub struct OlsAxis {
    name: String,
    unit: String,
    address: Option<u32>,
    width: u32,
    code: u32,
    signed: bool,
    factor: f64,
    bias: f64,
}

/// One named calibration map extracted from a `.ols` project.
#[derive(Debug, Clone, PartialEq)]
pub struct OlsNamedMap {
    /// DAMOS symbol or identifier.
    pub name: String,
    /// Human description shown in the WinOLS tree.
    pub description: String,
    /// Physical unit, e.g. `hPa`, `Nm` (empty if none).
    pub unit: String,
    /// `VALUE` (scalar), `CURVE` (1-D) or `MAP` (2-D).
    pub map_type: &'static str,
    /// Absolute ROM address (segment base + stored offset), as WinOLS displays it.
    pub address: u32,
    /// Row count (>=1).
    pub rows: u32,
    /// Column count (>=1).
    pub cols: u32,
    /// Bytes per cell (1/2/4/8).
    pub data_size: u32,
    pub cell_code: u32,
    pub signed: bool,
    pub x: OlsAxis,
    pub y: OlsAxis,
    /// Physical scaling factor.
    pub scale: f64,
    /// Physical scaling offset.
    pub offset: f64,
}

#[inline]
fn rd32(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes([b[o], b[o + 1], b[o + 2], b[o + 3]])
}

#[inline]
fn rdf64(b: &[u8], o: usize) -> f64 {
    let mut a = [0u8; 8];
    a.copy_from_slice(&b[o..o + 8]);
    f64::from_le_bytes(a)
}

fn is_text(b: &[u8], o: usize, n: usize) -> bool {
    if n == 0 || o + n > b.len() {
        return false;
    }
    let ok = b[o..o + n]
        .iter()
        .filter(|&&c| (0x20..0x7F).contains(&c) || c == 9 || c == 10 || c == 13 || c >= 0x80)
        .count();
    ok * 100 >= n * 85
}

fn is_ident(s: &str) -> bool {
    let bytes = s.as_bytes();
    if bytes.is_empty() || bytes.len() > 40 {
        return false;
    }
    let c = bytes[0];
    if !(c.is_ascii_alphabetic() || c == b'_') {
        return false;
    }
    bytes[1..]
        .iter()
        .all(|&c| c.is_ascii_alphanumeric() || c == b'_')
}

fn find_u32_le(b: &[u8], v: u32, from: usize) -> Option<usize> {
    let n = v.to_le_bytes();
    if from >= b.len() || b.len() < 4 {
        return None;
    }
    let mut i = from;
    while i + 4 <= b.len() {
        if b[i..i + 4] == n {
            return Some(i);
        }
        i += 1;
    }
    None
}

/// Read an MFC `CString` at `off`. Returns `(text, end_offset)`.
fn read_cstring(b: &[u8], off: usize, schema: u32, max_len: usize) -> Option<(String, usize)> {
    let n = b.len();
    if off + 4 > n {
        return None;
    }
    let slen = rd32(b, off) as i32;
    if schema >= 439 {
        match slen {
            -1 => return Some(("-".to_string(), off + 4)),
            -2 => return Some(("?".to_string(), off + 4)),
            -3 => return Some(("%".to_string(), off + 4)),
            _ => {}
        }
        if slen <= 0 {
            return Some((String::new(), off + 4));
        }
        let slen = slen as usize;
        if slen > max_len || off + 4 + slen > n || !is_text(b, off + 4, slen) {
            return None;
        }
        return Some((latin1(&b[off + 4..off + 4 + slen]), off + 4 + slen));
    }
    if slen < 0 || slen as usize > max_len {
        return None;
    }
    if slen == 0 {
        return Some((String::new(), off + 4));
    }
    let slen = slen as usize;
    let need = 4 + slen + 1;
    if off + need > n || !is_text(b, off + 4, slen) || b[off + 4 + slen] != 0 {
        return None;
    }
    Some((latin1(&b[off + 4..off + 4 + slen]), off + need))
}

fn latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|&c| c as char).collect()
}

/// Read a `CFolderRef` (comment/description with schema-gated child list).
fn read_cfolderref(b: &[u8], off: usize, schema: u32) -> Option<(String, usize)> {
    let n = b.len();
    let (name, mut o) = read_cstring(b, off, schema, 8192)?;
    if schema < 330 {
        return Some((name, o));
    }
    if schema >= 345 {
        if o + 4 > n {
            return None;
        }
        o += 4;
        if o + 4 > n {
            return None;
        }
        o += 4;
    }
    if o + 4 > n {
        return None;
    }
    let count = rd32(b, o);
    o += 4;
    if count > 0x1000 {
        return None;
    }
    if schema >= 345 && count > 0 {
        for _ in 0..count {
            let (_e, e_end) = read_cstring(b, o, schema, 8192)?;
            o = e_end;
            if o + 4 > n {
                return None;
            }
            o += 4;
        }
    }
    Some((name, o))
}

#[allow(clippy::too_many_arguments)]
fn classify_dims(kt: u32, mut a276: u32, a280: u32, mut a396: u32, mut a400: u32) -> (i64, i64) {
    if a396 > DIM_A396_MAX {
        a396 = 0;
    }
    if a400 > DIM_A400_MAX {
        a400 = 0;
    }
    if a276 > DIM_A276_MAX {
        a276 = 0;
    }
    if kt == 1 || kt == 2 {
        return (1, 1);
    }
    if kt == 3 {
        let x = if a396 > 0 {
            a396 as i64
        } else {
            let m = a276.max(a280) as i64;
            if m != 0 {
                m
            } else {
                1
            }
        };
        return (x, 1);
    }
    if kt == 5 {
        if a400 > 0 || a396 > 0 {
            return (
                if a400 > 0 { a400 as i64 } else { 1 },
                if a396 > 0 { a396 as i64 } else { 1 },
            );
        }
        return (
            if a280 > 0 { a280 as i64 } else { 1 },
            if a276 > 0 { a276 as i64 } else { 1 },
        );
    }
    if a400 > 0 && a396 > 0 {
        return (a400 as i64, a396 as i64);
    }
    if a280 > 0 || a276 > 0 {
        return (
            if a280 > 0 { a280 as i64 } else { 1 },
            if a276 > 0 { a276 as i64 } else { 1 },
        );
    }
    (1, 1)
}

fn bytes_from_dtype(dt: u32) -> u32 {
    match dt {
        2 | 3 => 2,
        4 | 5 | 6 | 7 => 4,
        10 | 11 | 12 | 13 => 8,
        _ => 1,
    }
}

fn cb_to_bytes(cb: u32) -> u32 {
    match cb {
        2 | 8 => 1,
        10 | 16 => 2,
        32 => 4,
        _ => 2,
    }
}

/// Advance past one axis sub-record; returns the offset after it.
fn read_axis(b: &[u8], start: usize, schema: u32) -> Option<(OlsAxis, usize)> {
    let n = b.len();
    let mut o = start;
    if o + 4 > n {
        return None;
    }
    let (name, o1) = read_cfolderref(b, o, schema)?;
    o = o1;
    let (unit, o2) = read_cstring(b, o, schema, 8192)?;
    o = o2;
    if o + 8 > n {
        return None;
    }
    let factor = rdf64(b, o);
    o += 8;
    if o + 8 > n {
        return None;
    }
    let bias = rdf64(b, o);
    o += 8;
    if o + 20 > n {
        return None;
    }
    let mut address = rd32(b, o + 4);
    let code = rd32(b, o + 8);
    let bits = rd32(b, o + 16);
    let mut signed = false;
    o += 20;
    if o + 2 > n {
        return None;
    }
    o += 2;
    if schema >= 264 {
        if o + 8 > n {
            return None;
        }
        o += 8;
    }
    if schema >= 241 {
        if o + 4 > n {
            return None;
        }
        o += 4;
    }
    if schema >= 8 {
        if o + 4 > n {
            return None;
        }
        o += 4;
    }
    if schema >= 12 {
        if o + 1 > n {
            return None;
        }
        signed = b[o] != 0;
        o += 1;
    }
    if schema >= 73 {
        if o + 4 > n {
            return None;
        }
        let ic = rd32(b, o) as usize;
        o += 4;
        if ic > 0x10000 || o + ic > n {
            return None;
        }
        o += ic;
    }
    if schema >= 77 {
        if o + 4 > n {
            return None;
        }
        o += 4;
    }
    if schema >= 91 {
        if o + 4 > n {
            return None;
        }
        if address == 0 || address == u32::MAX {
            address = rd32(b, o);
        }
        o += 4;
    }
    if schema >= 354 {
        let (_s, oe) = read_cstring(b, o, schema, 8192)?;
        o = oe;
    }
    if schema >= 372 {
        if o + 4 > n {
            return None;
        }
        let fc = rd32(b, o);
        o += 4;
        if fc > 0x1000 {
            return None;
        }
        for _ in 0..fc {
            let (_f, fe) = read_cfolderref(b, o, schema)?;
            o = fe;
        }
    }
    if schema >= 440 {
        if o + 4 > n {
            return None;
        }
        o += 4;
    }
    let address = (address != 0 && address != u32::MAX).then_some(address);
    let width = if code == 0 {
        cb_to_bytes(bits)
    } else {
        bytes_from_dtype(code)
    };
    Some((
        OlsAxis {
            name,
            unit,
            address,
            width,
            code,
            signed,
            factor,
            bias,
        },
        o,
    ))
}

const ENVELOPE: &[&str] = &[
    "(DAMOS)",
    "OLS 5.0 (Windows)",
    "Hexdump",
    "My maps",
    "Original",
    "Passenger car",
    "Engine",
    "Binary data",
    "0 (Original)",
    "Version 1",
];

struct RawMap {
    name: String,
    description: String,
    unit: String,
    rom_addr: u32,
    rom_end: u32,
    nx: i64,
    ny: i64,
    cell_dt: u32,
    signed: bool,
    x: OlsAxis,
    y: OlsAxis,
    cell_bits: u32,
    scale: f64,
    offset: f64,
}

/// Parse one Kennfeld record starting at its comment `CFolderRef`.
/// Returns the parsed map and the offset at which the next record may begin.
fn parse_map(
    b: &[u8],
    comment_off: usize,
    hard_limit: usize,
    schema: u32,
) -> Option<(RawMap, usize)> {
    let n = b.len();
    let (cm, mut o) = read_cfolderref(b, comment_off, schema)?;
    if ENVELOPE.contains(&cm.as_str()) || cm.starts_with("Imported from") {
        return None;
    }
    if !cm.is_empty() && !is_text(cm.as_bytes(), 0, cm.len()) {
        return None;
    }
    if n.checked_sub(o).map_or(true, |r| r < 20) {
        return None;
    }
    let kt = rd32(b, o);
    o += 4;
    o += 4;
    let cell_dt = rd32(b, o);
    o += 4;
    o += 4;
    let mut cell_bits = rd32(b, o);
    o += 4;
    if cell_bits != 2 && cell_bits != 10 && cell_bits != 16 {
        cell_bits = 10;
    }
    if schema < 80 || n.checked_sub(o).map_or(true, |r| r < 8) {
        return None;
    }
    o += 4;
    let (name, o1) = read_cstring(b, o, schema, 8192)?;
    o = o1;
    if !is_ident(&name) {
        return None;
    }
    if schema >= 298 {
        o += 4;
    }
    if schema >= 299 {
        o += 4;
    }
    if schema >= 94 {
        o += 4;
    }
    if schema >= 74 {
        o += 1;
    }
    if schema >= 123 {
        o += 4;
    }
    if schema >= 300 {
        o += 48; // 6 f64 scaling doubles
        if schema >= 67 {
            o += 48;
        }
    } else if schema >= 67 {
        o += 48;
    } else if schema >= 66 {
        o += 16;
    } else if schema < 59 {
        o += 8;
    }
    let signed = *b.get(o + 1)? != 0;
    o += 4; // inverse, signed, diff-vs-ref, mode
    if o + 20 > n {
        return None;
    }
    let a276 = rd32(b, o);
    o += 4;
    let a280 = rd32(b, o);
    o += 4;
    let a396 = rd32(b, o);
    o += 4;
    let a400 = rd32(b, o);
    o += 4;
    o += 4;
    let (nx, ny) = classify_dims(kt, a276, a280, a396, a400);
    if nx > DIM_A400_MAX as i64 || ny > DIM_A396_MAX as i64 || nx <= 0 || ny <= 0 {
        return None;
    }
    let (_label, o2) = read_cstring(b, o, schema, 8192)?;
    o = o2;
    let (unit, o3) = read_cstring(b, o, schema, 8192)?;
    o = o3;
    if o + 24 > n {
        return None;
    }
    let scale = rdf64(b, o);
    o += 8;
    let offset = rdf64(b, o);
    o += 8;
    let rom_addr = rd32(b, o);
    o += 4;
    let rom_end = rd32(b, o);
    o += 4;
    o += 4;
    if schema >= 264 {
        o += 8;
    }
    if schema >= 61 {
        o += 4;
    }
    if schema >= 105 {
        o += 16;
    }
    let (y, after_y) = read_axis(b, o, schema)?;
    let (x, after_x) = read_axis(b, after_y, schema)?;
    o = after_x;

    // Trailer `01 01 01` delimits the record; bounded scan.
    let trailer_start = o;
    let trailer_end = (trailer_start + 0x800).min(hard_limit);
    let mut rec_end = o;
    let mut i = trailer_start;
    while i + 3 <= trailer_end {
        if b[i] == 1 && b[i + 1] == 1 && b[i + 2] == 1 {
            rec_end = i + 3;
            break;
        }
        i += 1;
    }

    let unit = if unit.is_empty() { _label } else { unit };
    Some((
        RawMap {
            name,
            description: cm,
            unit,
            rom_addr,
            rom_end,
            nx,
            ny,
            cell_dt,
            signed,
            x,
            y,
            cell_bits,
            scale,
            offset,
        },
        rec_end,
    ))
}

fn find_map_region(b: &[u8], schema: u32) -> (usize, usize) {
    let n = b.len();
    let mut rend = n;
    if let Some(j) = find_u32_le(b, POSTZIP_HDR, 0) {
        if j > 0 {
            rend = j;
        }
    }
    let scan_end = (if rend > 32 { rend - 32 } else { rend }).min(0x10000);
    let mut off = 0x180usize;
    while off < scan_end {
        if off + 4 >= rend {
            break;
        }
        let l = rd32(b, off) as usize;
        if (4..=200).contains(&l) && off + 4 + l < rend && is_text(b, off + 4, l.min(32)) {
            if parse_map(b, off, rend, schema).is_some() {
                return (off, rend);
            }
        }
        off += 1;
    }
    (0x180, rend)
}

/// CPU budget for the record walk. Each failed offset does bounded but non-trivial work
/// (read_cfolderref etc), so an adversarial buffer could otherwise pin a core for minutes.
/// `MAX_SCAN_BYTES` caps how far into the region we scan; every real project's descriptor
/// region is well under this, so legitimate files are never truncated. `MAX_MAPS` caps
/// output size. Both are generous — this is a safety valve, not a functional limit.
const MAX_SCAN_BYTES: usize = 96 * 1024 * 1024;
const MAX_MAPS: usize = 200_000;

fn walk_maps(b: &[u8], rstart: usize, rend: usize, schema: u32, base: u32) -> Vec<OlsNamedMap> {
    let mut out = Vec::new();
    let n = b.len();
    let scan_limit = rstart.saturating_add(MAX_SCAN_BYTES);
    let mut off = rstart;
    while off + 8 < rend && off < scan_limit && out.len() < MAX_MAPS {
        if let Some((m, next)) = parse_map(b, off, rend, schema) {
            out.push(finalize(m, base));
            off = next;
            // Re-sync: skip forward to the next plausible record length prefix.
            let mut s = 0;
            while s < 64 && off < rend {
                if off + 4 > n {
                    break;
                }
                let peek = rd32(b, off);
                if (4..=200).contains(&peek) {
                    break;
                }
                off += 1;
                s += 1;
            }
            continue;
        }
        off += 1;
    }
    out
}

/// A flash-range segment base (nonzero, high byte in a known flash region). Bases come only
/// from FADECAFE descriptors or the validated M3-anchored directory, so no page-alignment
/// gate is applied — real bases are not always page-aligned (e.g. Simos19 0x80500300).
fn is_trusted_base(base: u32) -> bool {
    base != 0 && matches!(base >> 24, 0x08 | 0x80 | 0x90 | 0xA0 | 0xB0 | 0xC0)
}

fn finalize(m: RawMap, base: u32) -> OlsNamedMap {
    // WinOLS displays the absolute ROM address. Records store either the absolute address
    // (full u32 — most schemas, e.g. Simos19) or a segment-relative offset (Renault-class).
    // Add a trusted segment base ONLY to values that are still smaller offsets; leave
    // already-absolute addresses untouched so a mis-detected base can never corrupt them.
    let address = if is_trusted_base(base) && m.rom_addr < base {
        base.wrapping_add(m.rom_addr)
    } else {
        m.rom_addr
    };
    let data_size = if m.cell_dt != 0 {
        bytes_from_dtype(m.cell_dt)
    } else {
        let mut cb = cb_to_bytes(m.cell_bits);
        if m.rom_addr > 0 && m.rom_end > m.rom_addr && m.nx > 0 && m.ny > 0 {
            let dbytes = m.rom_end - m.rom_addr;
            let cells = (m.nx * m.ny) as u32;
            if cells > 0 {
                let cs = dbytes / cells;
                if cs == 1 || cs == 2 || cs == 4 {
                    cb = cs;
                }
            }
        }
        cb
    };
    let map_type = if m.nx <= 1 && m.ny <= 1 {
        "VALUE"
    } else if m.ny <= 1 {
        "CURVE"
    } else {
        "MAP"
    };
    OlsNamedMap {
        name: m.name,
        description: m.description,
        unit: m.unit,
        map_type,
        address,
        rows: m.ny as u32,
        cols: m.nx as u32,
        data_size,
        cell_code: m.cell_dt,
        signed: m.signed,
        x: m.x,
        y: m.y,
        scale: if m.scale != 0.0 { m.scale } else { 1.0 },
        offset: m.offset,
    }
}

/// A `(base, end)` pair in the segment directory looks like a flash segment.
fn looks_like_segment_pair(base: u32, end: u32) -> bool {
    // Require a non-trivial flash base first (also bounds the subtraction below).
    // Flash addresses live in a handful of high bytes across ECU families
    // (0xA0 SH, 0x80 TriCore, 0x00/0x08 PPC, ...).
    if base < 0x0001_0000 || base >= end {
        return false;
    }
    (end - base) as u64 + 1 <= MAX_SEG_SIZE as u64
}

/// Detect the segment base address (the address the stored map offsets are relative to).
///
/// Two sources, in order: (1) FADECAFE/CAFEAFFE ROM-segment descriptors (modern projects
/// with sentinels); (2) the segment directory — a run of ascending `(base, end)` u32 pairs
/// near the firmware image (projects like Renault EMS3155 that carry no sentinels).
/// Returns `None` when neither is found (map addresses then stay in stored/offset form).
fn detect_segment_base(b: &[u8]) -> Option<u32> {
    let n = b.len();
    let mut min_base: Option<u32> = None;
    let mut pos = 0usize;
    while let Some(j) = find_u32_le(b, SENTINEL_A, pos) {
        pos = j + 1;
        if j + 8 > n || rd32(b, j + 4) != SENTINEL_B {
            continue;
        }
        if j < DESC_PRE_OFF {
            continue;
        }
        let desc_off = j - DESC_PRE_OFF;
        if desc_off < PROJ_SLOT_LEN || desc_off + 32 > n {
            continue;
        }
        let d3 = rd32(b, desc_off + 12) & 0x7FFF_FFFF;
        let d4 = rd32(b, desc_off + 16) & 0x7FFF_FFFF;
        if d3 >= d4 || d4 - d3 + 1 > MAX_SEG_SIZE {
            continue;
        }
        // A base of 0 means the descriptor stored 0x80000000 (high bit only) and the mask
        // stripped it — the true base is not recoverable here, so skip rather than emit a
        // misleading zero.
        if d3 == 0 {
            continue;
        }
        min_base = Some(min_base.map_or(d3, |m| m.min(d3)));
    }
    if min_base.is_some() {
        return min_base;
    }
    // The segment directory sits just after the firmware-image header, which is anchored
    // by M3 (per-Version directory sentinel). Part-number ASCII strings separate M3 from
    // the pair table, so scan a bounded window after M3 for the first ascending pair-run.
    // This avoids the pair-shaped pointer noise scattered through the raw flash image.
    if let Some(anchor) = find_u32_le(b, M3, 0) {
        if let Some(base) = detect_segment_directory_base(b, anchor, anchor.saturating_add(0x2000))
        {
            return Some(base);
        }
    }
    // No trusted base source. Deliberately do NOT guess (a frequent-value heuristic picked
    // DFLASH 0xC0000000 for MG1, and page-alignment guards reject real bases like Simos's
    // 0x80500300). Callers get segment-relative addresses for these projects — honest, not
    // an authoritative-looking wrong absolute. Locating their segment tables is follow-up.
    None
}

/// Find the segment directory within `[start, limit)` and return its minimum base.
/// The directory is >=2 ascending `(base, end)` u32 pairs (stride 8) sharing a high byte.
fn detect_segment_directory_base(b: &[u8], start: usize, limit: usize) -> Option<u32> {
    let n = b.len();
    let end = limit.min(n);
    let mut o = start.min(n);
    while o + 16 <= end {
        let b0 = rd32(b, o);
        let e0 = rd32(b, o + 4);
        if !looks_like_segment_pair(b0, e0) {
            o += 4;
            continue;
        }
        let hi = b0 >> 24;
        let b1 = rd32(b, o + 8);
        let e1 = rd32(b, o + 12);
        if looks_like_segment_pair(b1, e1) && (b1 >> 24) == hi && b1 >= e0 {
            // Real directory run: extend to the true minimum base.
            let mut min_base = b0.min(b1);
            let mut prev_end = e1;
            let mut k = o + 16;
            while k + 8 <= n {
                let bk = rd32(b, k);
                let ek = rd32(b, k + 4);
                if !looks_like_segment_pair(bk, ek) || (bk >> 24) != hi || bk < prev_end {
                    break;
                }
                min_base = min_base.min(bk);
                prev_end = ek;
                k += 8;
            }
            return Some(min_base);
        }
        o += 4;
    }
    None
}

/// Parse the header, returning `format_version` if this is a WinOLS `.ols` container.
fn header_format_version(b: &[u8]) -> Option<u32> {
    if b.len() < HDR_SIZE {
        return None;
    }
    if rd32(b, 0) != MAGIC_VAL || &b[4..15] != SIG || b[0x0F] != 0 {
        return None;
    }
    Some(rd32(b, 0x10))
}

/// Extract every named calibration map from a WinOLS `.ols` project buffer.
///
/// Returns an empty vector (not an error) when the file is a WinOLS container with no
/// decodable map records. Returns `Err` only when `bytes` is not a WinOLS `.ols` file.
pub fn extract_ols_named_maps(bytes: &[u8]) -> Result<Vec<OlsNamedMap>, String> {
    Ok(extract_ols_named_maps_with_base(bytes)?.1)
}

/// Like [`extract_ols_named_maps`] but also returns the detected segment base (0 when none
/// was found, i.e. addresses are already segment-relative). Callers that need to locate a
/// map inside the extracted firmware image compute `offset = address - base`.
pub fn extract_ols_named_maps_with_base(bytes: &[u8]) -> Result<(u32, Vec<OlsNamedMap>), String> {
    let fmt = header_format_version(bytes).ok_or("not a WinOLS .ols file")?;
    // Old-format (pre-200) projects store the ROM image directly and have no DDS map
    // records; nothing to extract here.
    let base = if fmt >= MODERN_FMT_MIN {
        detect_segment_base(bytes).unwrap_or(0)
    } else {
        0
    };
    // Old format keeps a version fence at M1 but no Kennfeld records in this layout.
    if fmt < MODERN_FMT_MIN && find_u32_le(bytes, M1, 0).is_none() {
        return Ok((base, Vec::new()));
    }
    let (rstart, rend) = find_map_region(bytes, fmt);
    Ok((base, walk_maps(bytes, rstart, rend, fmt, base)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn header_and_dims_helpers() {
        // classify_dims mirrors the reference: scalar, curve, map.
        assert_eq!(classify_dims(1, 0, 0, 0, 0), (1, 1));
        assert_eq!(classify_dims(3, 9, 0, 9, 0), (9, 1));
        assert_eq!(classify_dims(5, 0, 0, 8, 9), (9, 8));
        assert!(!is_ident(""));
        assert!(is_ident("Workshop_Load_Response"));
        assert!(!is_ident("9bad"));
    }

    #[test]
    fn rejects_non_ols() {
        assert!(extract_ols_named_maps(b"not an ols file at all........").is_err());
    }
}
