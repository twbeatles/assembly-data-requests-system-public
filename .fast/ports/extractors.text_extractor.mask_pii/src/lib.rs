//! Rust port of extractors.text_extractor.mask_pii (scripts/extractors/text_extractor.py:72).
//! Manual equivalents of _PHONE_RE / _RRN_RE / _EMAIL_RE with Python `re` semantics
//! (leftmost match, greedy quantifiers, backtracking order: outer optional first).
//!
//! NOTE: `\d` is implemented as ASCII 0-9. Python `\d` also matches other Unicode
//! decimal digits; such inputs would match in Python but not here. Recorded and edge
//! verification decides; extend `is_d` to Unicode Nd ranges if it ever mismatches.
//! `\s` uses the measured set from scripts/search/lang.py (NOSPACE_CODEPOINTS).

use pyo3::prelude::*;

const NOSPACE: &[u32] = &[
    9, 10, 11, 12, 13, 28, 29, 30, 31, 32, 133, 160, 5760, 8192, 8193, 8194, 8195, 8196,
    8197, 8198, 8199, 8200, 8201, 8202, 8232, 8233, 8239, 8287, 12288,
];

#[inline]
fn is_ws(c: char) -> bool {
    NOSPACE.contains(&(c as u32))
}

#[inline]
fn is_d(c: char) -> bool {
    c.is_ascii_digit()
}

fn is_chem(c: char) -> bool {
    matches!(c, 'A'..='Z' | 'a'..='z' | '0'..='9' | '.' | '_' | '%' | '+' | '-')
}

fn is_domain_main(c: char) -> bool {
    matches!(c, 'A'..='Z' | 'a'..='z' | '0'..='9' | '.' | '-')
}

fn is_domain_tld(c: char) -> bool {
    matches!(c, 'A'..='Z' | 'a'..='z')
}

fn is_lookahead_block(c: char) -> bool {
    matches!(c, 'A'..='Z' | 'a'..='z' | '0'..='9' | '-')
}

fn all_in(t: &[char], from: usize, len: usize, pred: fn(char) -> bool) -> bool {
    from + len <= t.len() && t[from..from + len].iter().all(|&c| pred(c))
}

/// Returns (match end, replacement).
fn match_phone(t: &[char], i: usize) -> Option<(usize, String)> {
    if t.get(i) != Some(&'0') {
        return None;
    }
    // (?<![\d-]0): char before this '0' is not a digit or '-'.
    if i > 0 && (is_d(t[i - 1]) || t[i - 1] == '-') {
        return None;
    }
    if t.get(i + 1) != Some(&'1') {
        return None;
    }
    let g1 = *t.get(i + 2)?;
    if !matches!(g1, '0' | '1' | '6' | '7' | '8' | '9') {
        return None;
    }
    let j = i + 3;
    let sep1 = |c: char| c == '-' || c == '.' || c == ')' || is_ws(c);
    // Greedy order: sep1 take -> skip (outer), mid 4 -> 3, sep2 take -> skip (inner).
    let mut j1_opts = [j; 2];
    let mut n1 = 1;
    if t.get(j).is_some_and(|&c| sep1(c)) {
        j1_opts = [j + 1, j];
        n1 = 2;
    }
    for j1 in j1_opts.iter().take(n1) {
        for mid in [4, 3] {
            if !all_in(t, *j1, mid, is_d) {
                continue;
            }
            let m1 = *j1 + mid;
            let mut j2_opts = [m1; 2];
            let mut n2 = 1;
            if t.get(m1).is_some_and(|&c| c == '-' || c == '.' || is_ws(c)) {
                j2_opts = [m1 + 1, m1];
                n2 = 2;
            }
            for j2 in j2_opts.iter().take(n2) {
                if !all_in(t, *j2, 4, is_d) {
                    continue;
                }
                let end = *j2 + 4;
                if end < t.len() && is_d(t[end]) {
                    continue; // (?!\d)
                }
                let g3: String = t[*j2..end].iter().collect();
                return Some((end, format!("01{g1}-****-{g3}")));
            }
        }
    }
    None
}

/// Returns (match end, replacement).
fn match_rrn(t: &[char], i: usize) -> Option<(usize, String)> {
    if !t.get(i).is_some_and(|&c| is_d(c)) {
        return None;
    }
    // (?<![\d-]\d): char before the first digit is not a digit or '-'.
    if i > 0 && (is_d(t[i - 1]) || t[i - 1] == '-') {
        return None;
    }
    if !all_in(t, i + 1, 5, is_d) {
        return None;
    }
    let j = i + 6;
    let mut j_opts = [j; 2];
    let mut n = 1;
    if t.get(j).is_some_and(|&c| c == '-' || c == '.' || is_ws(c)) {
        j_opts = [j + 1, j];
        n = 2;
    }
    for jo in j_opts.iter().take(n) {
        let g2 = match t.get(*jo) {
            Some(&c) if ('1'..='4').contains(&c) => c,
            _ => continue,
        };
        if !all_in(t, *jo + 1, 6, is_d) {
            continue;
        }
        let end = *jo + 7;
        if end < t.len() && is_d(t[end]) {
            continue; // (?!\d)
        }
        let g1: String = t[i..i + 6].iter().collect();
        return Some((end, format!("{g1}-{g2}******")));
    }
    None
}

/// Returns (match end, masked replacement).
fn match_email(t: &[char], i: usize) -> Option<(usize, String)> {
    if !t.get(i).is_some_and(|&c| is_chem(c)) {
        return None;
    }
    // Lookbehind: previous char is not a local-part char.
    if i > 0 && is_chem(t[i - 1]) {
        return None;
    }
    let mut k = i;
    while k < t.len() && is_chem(t[k]) {
        k += 1;
    }
    if k >= t.len() || t[k] != '@' {
        return None;
    }
    let local: String = t[i..k].iter().collect();
    let d0 = k + 1;
    // Greedy: longest main first, then longest tld first (engine backtrack order).
    let max_main = t.len().saturating_sub(d0);
    for main_len in (1..=max_main).rev() {
        if !all_in(t, d0, main_len, is_domain_main) {
            continue;
        }
        // Greedy `+` takes the longest run first; shorter runs are covered as the
        // loop descends, and non-run prefixes fail `all_in`.
        if d0 + main_len >= t.len() || t[d0 + main_len] != '.' {
            continue;
        }
        let t0 = d0 + main_len + 1;
        let max_tld = t.len().saturating_sub(t0);
        if max_tld < 2 {
            continue;
        }
        for tld_len in (2..=max_tld).rev() {
            if !all_in(t, t0, tld_len, is_domain_tld) {
                continue;
            }
            let end = t0 + tld_len;
            if end < t.len() && is_lookahead_block(t[end]) {
                continue;
            }
            let domain: String = t[d0..end].iter().collect();
            return Some((end, mask_email(&local, &domain)));
        }
    }
    None
}

fn mask_email(prefix: &str, domain: &str) -> String {
    let n: usize = prefix.chars().count();
    if n <= 2 {
        let first: String = prefix.chars().take(1).collect();
        format!("{first}*@{domain}")
    } else {
        let head: String = prefix.chars().take(2).collect();
        format!("{head}***@{domain}")
    }
}

fn sub_all(t: &[char], f: fn(&[char], usize) -> Option<(usize, String)>) -> String {
    let mut out = String::with_capacity(t.len());
    let mut i = 0;
    while i < t.len() {
        if let Some((end, rep)) = f(t, i) {
            out.push_str(&rep);
            i = end;
        } else {
            out.push(t[i]);
            i += 1;
        }
    }
    out
}

#[pyfunction]
#[allow(unused_variables)]
fn mask_pii(text: &Bound<'_, PyAny>) -> PyResult<String> {
    // `if not text: return ""`
    if !text.is_truthy()? {
        return Ok(String::new());
    }
    let s: String = text.extract().map_err(|_| {
        pyo3::exceptions::PyTypeError::new_err("expected str")
    })?;
    let chars: Vec<char> = s.chars().collect();
    let t = sub_all(&chars, match_phone);
    let t_chars: Vec<char> = t.chars().collect();
    let t2 = sub_all(&t_chars, match_rrn);
    if !t2.contains('@') {
        return Ok(t2);
    }
    let t2_chars: Vec<char> = t2.chars().collect();
    Ok(sub_all(&t2_chars, match_email))
}

#[pymodule]
fn fa_extractors_text_extractor_mask_pii(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(mask_pii, m)?)?;
    Ok(())
}
