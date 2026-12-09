//! Coarse calibration regions, using block padding, smoothness and monotonic runs.

pub fn detect(bytes: &[u8]) -> Vec<(u32, u32)> {
    const MAX_SCAN: usize = 128 * 1024 * 1024; // 128 MiB
    const BLOCK: usize = 0x1000;
    const GAP_ALLOW: usize = 4; // in blocks
    const MIN_LEN_BLOCKS: usize = 32; // 128 KiB

    if bytes.len() > MAX_SCAN {
        return vec![];
    }

    if bytes.len() < BLOCK * MIN_LEN_BLOCKS {
        return vec![];
    }

    let n_blocks = bytes.len() / BLOCK;

    // Per-block metrics.
    let mut pad = vec![0f32; n_blocks];
    let mut smooth = vec![0f32; n_blocks];
    let mut mono = vec![0u16; n_blocks];

    for bi in 0..n_blocks {
        let off = bi * BLOCK;
        let blk = &bytes[off..off + BLOCK];

        // Padding ratio (0x00 + 0xFF).
        let mut pcount = 0u32;
        for &b in blk {
            if b == 0x00 || b == 0xFF {
                pcount += 1;
            }
        }
        pad[bi] = pcount as f32 / BLOCK as f32;

        // Smoothness: mean abs diff of u16 little-endian words.
        let mut prev: Option<u16> = None;
        let mut dsum = 0u64;
        let mut dcnt = 0u64;
        let mut inc_run = 0u16;
        let mut dec_run = 0u16;
        let mut mono_runs = 0u16;

        let mut j = 0usize;
        while j + 1 < blk.len() {
            let w = u16::from_le_bytes([blk[j], blk[j + 1]]);
            if let Some(p) = prev {
                let diff = (p as i32 - w as i32).abs() as u64;
                dsum += diff;
                dcnt += 1;

                // Monotonic runs on sign of diff.
                if w > p {
                    inc_run = inc_run.saturating_add(1);
                    dec_run = 0;
                } else if w < p {
                    dec_run = dec_run.saturating_add(1);
                    inc_run = 0;
                } else {
                    // equal Ă˘â‚¬â€ś keep runs but do not extend
                }

                // Count a run once it passes threshold.
                if inc_run == 8 || dec_run == 8 {
                    mono_runs = mono_runs.saturating_add(1);
                }
            }
            prev = Some(w);
            j += 2;
        }

        smooth[bi] = if dcnt == 0 {
            0.0
        } else {
            (dsum as f32) / (dcnt as f32)
        };
        mono[bi] = mono_runs;
    }

    // Map-likeness score.
    let smooth_thr = 25000.0f32;
    let mut score = vec![0f32; n_blocks];
    for bi in 0..n_blocks {
        if pad[bi] > 0.98 {
            score[bi] = 0.0;
            continue;
        }
        let sm_norm = ((smooth_thr - smooth[bi]) / smooth_thr).clamp(0.0, 1.0);
        let mono_norm = (mono[bi] as f32 / 20.0).clamp(0.0, 1.0);
        score[bi] = 0.6 * sm_norm + 0.4 * mono_norm;
    }

    // Candidate mask.
    let mask: Vec<bool> = score.iter().map(|v| *v >= 0.55).collect();

    // Segmentization with small gaps.
    let mut segs: Vec<(usize, usize)> = Vec::new();
    let mut i = 0usize;
    while i < n_blocks {
        if !mask[i] {
            i += 1;
            continue;
        }

        let start = i;
        let mut last = i;
        let mut gap = 0usize;
        i += 1;

        while i < n_blocks {
            if mask[i] {
                last = i;
                gap = 0;
            } else {
                gap += 1;
                if gap > GAP_ALLOW {
                    break;
                }
            }
            i += 1;
        }

        if last >= start && last - start + 1 >= MIN_LEN_BLOCKS {
            segs.push((start, last));
        }
    }

    // Refine starts (trim to first block with monotonic evidence when possible).
    let mut out: Vec<(u32, u32)> = Vec::new();
    for (s, e) in segs {
        let mut s_ref = s;
        // Find first block with some monotonicity; this tends to align to real calibration boundaries.
        for bi in s..=e {
            if mono[bi] >= 4 {
                s_ref = bi;
                break;
            }
        }

        let start_off = (s_ref * BLOCK) as u32;
        let end_off = ((e + 1) * BLOCK - 1) as u32;
        out.push((start_off, end_off));
    }

    // Keep only a few biggest segments.
    out.sort_by_key(|(s, e)| std::cmp::Reverse(*e as i64 - *s as i64 + 1));
    out.truncate(3);
    out
}
