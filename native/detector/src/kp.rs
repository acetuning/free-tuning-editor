use anyhow::{Context, Result};
use std::collections::HashSet;
use std::io::{Cursor, Read};
use std::path::Path;

#[derive(Debug, Clone)]
pub struct KpMapDef {
    pub name: String,
    pub rows: u16,
    pub cols: u16,
    pub field_addr: u32,
    pub axis_x_addr: u32,
    pub axis_y_addr: u32,
}

pub fn load_kp_maps(path: &Path) -> Result<Vec<KpMapDef>> {
    let bytes = std::fs::read(path).with_context(|| format!("read kp {}", path.display()))?;
    let intern = extract_intern(&bytes)?;
    Ok(parse_intern_maps(&intern))
}

const MODERN_COLS_OFFSET: usize = 157;
const MODERN_ROWS_OFFSET: usize = 161;
const MODERN_FIELD_ADDR_OFFSET: usize = 201;
const MODERN_AXIS_X_ADDR_OFFSET: usize = 281;
const MODERN_AXIS_Y_ADDR_OFFSET: usize = 380;

const LEGACY_ROWS_OFFSET: usize = 0x5E;
const LEGACY_COLS_OFFSET: usize = 0x74;
const LEGACY_FIELD_ADDR_OFFSET: usize = 0x8A;

fn extract_intern(kp_bytes: &[u8]) -> Result<Vec<u8>> {
    let zip_start = kp_bytes
        .windows(4)
        .position(|w| w == b"PK\x03\x04")
        .context("kp zip header not found")?;

    let cursor = Cursor::new(&kp_bytes[zip_start..]);
    let mut archive = zip::ZipArchive::new(cursor).context("kp zip invalid")?;

    let mut intern_idx: Option<usize> = None;
    for i in 0..archive.len() {
        let name = {
            let f = archive.by_index(i)?;
            f.name().to_string()
        };
        if name.eq_ignore_ascii_case("intern") {
            intern_idx = Some(i);
            break;
        }
    }
    let idx = intern_idx.unwrap_or(0);
    let mut f = archive.by_index(idx)?;
    let mut out = Vec::with_capacity(f.size() as usize);
    f.read_to_end(&mut out)?;
    Ok(out)
}

fn is_kp_name_byte(value: u8) -> bool {
    // Printable ASCII or Latin-1 supplement, but NOT 0xFF: 0xFF is record padding, and
    // accepting it turned `FF FF FF FF` into a bogus "ÿÿÿÿ" map name.
    (0x20..=0x7e).contains(&value) || (0xa0..=0xfe).contains(&value)
}

/// A plausible KP map name: printable, and carrying at least one ASCII alphanumeric so
/// padding/garbage runs (e.g. all-punctuation or high-byte fill) are rejected. Real map
/// names always contain letters or digits.
fn is_plausible_kp_name(bytes: &[u8]) -> bool {
    !bytes.is_empty()
        && bytes.iter().all(|b| is_kp_name_byte(*b))
        && bytes.iter().any(|b| b.is_ascii_alphanumeric())
}

fn decode_kp_name(raw: &[u8]) -> String {
    raw.iter().map(|byte| char::from(*byte)).collect()
}

fn read_u32_le(bytes: &[u8], offset: usize) -> Option<u32> {
    (offset + 4 <= bytes.len()).then(|| {
        u32::from_le_bytes([
            bytes[offset],
            bytes[offset + 1],
            bytes[offset + 2],
            bytes[offset + 3],
        ])
    })
}

fn push_kp_map(
    out: &mut Vec<KpMapDef>,
    seen: &mut HashSet<String>,
    name: String,
    rows: u32,
    cols: u32,
    field_addr: u32,
    axis_x_addr: u32,
    axis_y_addr: u32,
) {
    if field_addr == 0 || rows == 0 || cols == 0 {
        return;
    }
    if rows > u16::MAX as u32 || cols > u16::MAX as u32 {
        return;
    }

    let key = format!("{name}|{field_addr:08x}");
    if seen.contains(&key) {
        return;
    }
    seen.insert(key);

    out.push(KpMapDef {
        name,
        rows: rows as u16,
        cols: cols as u16,
        field_addr,
        axis_x_addr,
        axis_y_addr,
    });
}

fn parse_modern_map(intern: &[u8], end: usize, name: &str) -> Option<KpMapDef> {
    let _ = read_u32_le(intern, end + MODERN_AXIS_Y_ADDR_OFFSET)?;
    let cols = intern.get(end + MODERN_COLS_OFFSET).copied()? as u32;
    let rows = intern.get(end + MODERN_ROWS_OFFSET).copied()? as u32;
    let field_addr = read_u32_le(intern, end + MODERN_FIELD_ADDR_OFFSET)?;
    if rows == 0 || cols == 0 || field_addr == 0 {
        return None;
    }

    Some(KpMapDef {
        name: name.to_string(),
        rows: rows as u16,
        cols: cols as u16,
        field_addr,
        axis_x_addr: read_u32_le(intern, end + MODERN_AXIS_X_ADDR_OFFSET).unwrap_or(0),
        axis_y_addr: read_u32_le(intern, end + MODERN_AXIS_Y_ADDR_OFFSET).unwrap_or(0),
    })
}

fn parse_legacy_map(intern: &[u8], end: usize, name: &str) -> Option<KpMapDef> {
    let rows = read_u32_le(intern, end + LEGACY_ROWS_OFFSET)?;
    let cols = read_u32_le(intern, end + LEGACY_COLS_OFFSET).unwrap_or(1);
    let field_addr = read_u32_le(intern, end + LEGACY_FIELD_ADDR_OFFSET)?;
    if rows == 0 || cols == 0 || field_addr == 0 {
        return None;
    }

    let cols = cols.min(64);
    if rows > 8192 || cols == 0 {
        return None;
    }

    Some(KpMapDef {
        name: name.to_string(),
        rows: rows.min(u16::MAX as u32) as u16,
        cols: cols as u16,
        field_addr,
        axis_x_addr: 0,
        axis_y_addr: 0,
    })
}

fn parse_intern_maps(intern: &[u8]) -> Vec<KpMapDef> {
    let mut out = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    if intern.len() < 128 {
        return out;
    }

    let max = intern.len().saturating_sub(8);
    for i in 4..max {
        let nlen = u32::from_le_bytes([intern[i - 4], intern[i - 3], intern[i - 2], intern[i - 1]])
            as usize;
        if nlen < 3 || nlen > 64 {
            continue;
        }
        let end = i + nlen;
        if end >= intern.len() {
            continue;
        }

        let name_bytes = &intern[i..end];
        if !is_plausible_kp_name(name_bytes) {
            continue;
        }
        let name = decode_kp_name(name_bytes);

        if let Some(candidate) = parse_modern_map(intern, end, &name) {
            push_kp_map(
                &mut out,
                &mut seen,
                candidate.name,
                candidate.rows as u32,
                candidate.cols as u32,
                candidate.field_addr,
                candidate.axis_x_addr,
                candidate.axis_y_addr,
            );
            continue;
        }

        if let Some(candidate) = parse_legacy_map(intern, end, &name) {
            push_kp_map(
                &mut out,
                &mut seen,
                candidate.name,
                candidate.rows as u32,
                candidate.cols as u32,
                candidate.field_addr,
                candidate.axis_x_addr,
                candidate.axis_y_addr,
            );
        }
    }

    out
}

#[cfg(test)]
mod tests {
    use super::parse_intern_maps;

    #[test]
    fn parses_modern_layout_record() {
        let name = b"DTC OBD2 TABLE";
        let start = 4usize;
        let end = start + name.len();
        let mut intern = vec![0u8; end + 520];
        intern[0..4].copy_from_slice(&(name.len() as u32).to_le_bytes());
        intern[start..end].copy_from_slice(name);
        intern[end + 157] = 1;
        intern[end + 161] = 34;
        intern[end + 201..end + 205].copy_from_slice(&0x0011A4ECu32.to_le_bytes());
        intern[end + 281..end + 285].copy_from_slice(&0x00000010u32.to_le_bytes());
        intern[end + 380..end + 384].copy_from_slice(&0x00000020u32.to_le_bytes());

        let maps = parse_intern_maps(&intern);
        assert_eq!(maps.len(), 1);
        assert_eq!(maps[0].name, "DTC OBD2 TABLE");
        assert_eq!(maps[0].rows, 34);
        assert_eq!(maps[0].cols, 1);
        assert_eq!(maps[0].field_addr, 0x0011A4EC);
    }

    #[test]
    fn parses_legacy_layout_record_with_latin1_name() {
        let name = b"Table code de d\xe9faut OBD  N\xb01";
        let start = 4usize;
        let end = start + name.len();
        let mut intern = vec![0u8; end + 520];
        intern[0..4].copy_from_slice(&(name.len() as u32).to_le_bytes());
        intern[start..end].copy_from_slice(name);
        intern[end + 0x5E..end + 0x62].copy_from_slice(&512u32.to_le_bytes());
        intern[end + 0x74..end + 0x78].copy_from_slice(&1u32.to_le_bytes());
        intern[end + 0x8A..end + 0x8E].copy_from_slice(&0x0029C17Eu32.to_le_bytes());

        let maps = parse_intern_maps(&intern);
        assert_eq!(maps.len(), 1);
        assert_eq!(maps[0].name, "Table code de défaut OBD  N°1");
        assert_eq!(maps[0].rows, 512);
        assert_eq!(maps[0].cols, 1);
        assert_eq!(maps[0].field_addr, 0x0029C17E);
        assert_eq!(maps[0].axis_x_addr, 0);
        assert_eq!(maps[0].axis_y_addr, 0);
    }
}
