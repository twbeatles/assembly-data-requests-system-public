//! Rust port of extractors.ledger.dates.normalize_ledger_date
//! (scripts/extractors/ledger/dates.py, ref_year edition).
//!
//! Manual equivalents of the anchored patterns with Python `re` semantics:
//! leftmost match, greedy quantifiers, `$` == end of the (already stripped) string.
//! Acceptance does not depend on backtracking order here (captures determine the
//! result and every viable path captures the same numbers), so all combinations
//! are tried for existence.
//!
//! `\d` is ASCII 0-9 only (Python also matches other Unicode decimal digits;
//! recorded + edge verification decides — extend on mismatch). `\s` uses the
//! measured set from scripts/search/lang.py.

use pyo3::prelude::*;

const NOSPACE: &[u32] = &[
    9, 10, 11, 12, 13, 28, 29, 30, 31, 32, 133, 160, 5760, 8192, 8193, 8194, 8195, 8196,
    8197, 8198, 8199, 8200, 8201, 8202, 8232, 8233, 8239, 8287, 12288,
];

#[inline]
fn is_ws(c: char) -> bool {
    NOSPACE.contains(&(c as u32))
}

fn is_valid_date(y: i128, m: i64, d: i64) -> PyResult<bool> {
    // datetime.date() converts via C int: out-of-range huge ints raise
    // OverflowError (verified: date(10**30,1,1) -> OverflowError).
    if y > i32::MAX as i128 || y < i32::MIN as i128 {
        return Err(pyo3::exceptions::PyOverflowError::new_err(
            "Python int too large to convert to C int",
        ));
    }
    let y = y as i64;
    if !(1..=9999).contains(&y) {
        return Ok(false);
    }
    let dim: i64 = match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => {
            if y % 4 == 0 && (y % 100 != 0 || y % 400 == 0) {
                29
            } else {
                28
            }
        }
        _ => 0,
    };
    Ok(dim > 0 && (1..=dim).contains(&d))
}

/// `int(s, 10)` semantics for plausible inputs: surrounding whitespace stripped,
/// optional sign, digits with single separating underscores. >4300 digits is a
/// ValueError (CPython limit). Saturates at i128 bounds.
fn parse_py_int(s: &str) -> Result<i128, ()> {
    let t: Vec<char> = s.chars().collect();
    let mut a = 0;
    let mut b = t.len();
    while a < b && is_ws(t[a]) {
        a += 1;
    }
    while b > a && is_ws(t[b - 1]) {
        b -= 1;
    }
    if a >= b {
        return Err(());
    }
    let mut i = a;
    let mut neg = false;
    if t[i] == '+' || t[i] == '-' {
        neg = t[i] == '-';
        i += 1;
    }
    let mut val: i128 = 0;
    let mut digits = 0usize;
    let mut prev_digit = false;
    let mut any = false;
    while i < b {
        let c = t[i];
        if c.is_ascii_digit() {
            digits += 1;
            if digits > 4300 {
                return Err(());
            }
            val = val.saturating_mul(10).saturating_add((c as i128) - ('0' as i128));
            prev_digit = true;
            any = true;
        } else if c == '_' && prev_digit && i + 1 < b && t[i + 1].is_ascii_digit() {
            prev_digit = false;
        } else {
            return Err(());
        }
        i += 1;
    }
    if !any {
        return Err(());
    }
    Ok(if neg { -val } else { val })
}

fn skip_ws(t: &[char], mut p: usize) -> usize {
    while p < t.len() && is_ws(t[p]) {
        p += 1;
    }
    p
}

fn digits_at(t: &[char], p: usize, n: usize) -> Option<(i64, usize)> {
    if p + n > t.len() {
        return None;
    }
    let mut v: i64 = 0;
    for c in &t[p..p + n] {
        if !c.is_ascii_digit() {
            return None;
        }
        v = v * 10 + (*c as i64 - '0' as i64);
    }
    Some((v, p + n))
}

const DAY_CHARS: [char; 7] = ['월', '화', '수', '목', '금', '토', '일'];

/// `(?:\(\s*[월화수목금토일](?:요일)?\s*\))?` — returns positions after an optional
/// suffix: taking it when present, plus always the skip option.
fn suffix_ends(t: &[char], p: usize) -> Vec<usize> {
    let mut out = vec![p];
    let mut q = p;
    if q < t.len() && t[q] == '(' {
        q += 1;
        q = skip_ws(t, q);
        if q < t.len() && DAY_CHARS.contains(&t[q]) {
            q += 1;
            if q + 1 < t.len() && t[q] == '요' && t[q + 1] == '일' {
                q += 2;
            }
            q = skip_ws(t, q);
            if q < t.len() && t[q] == ')' {
                out.push(q + 1);
            }
        }
    }
    out
}

/// Shared tail after year-sep-month-sep-day: optional [.일], WS, optional suffix, end.
fn tail_accepts(t: &[char], p: usize) -> bool {
    let mut ps = vec![p];
    if p < t.len() && (t[p] == '.' || t[p] == '일') {
        ps.push(p + 1);
    }
    for q in ps {
        let q = skip_ws(t, q);
        for e in suffix_ends(t, q) {
            if e == t.len() {
                return true;
            }
        }
    }
    false
}

fn match_ymd(t: &[char]) -> Option<(i64, i64, i64)> {
    let (y, mut p) = digits_at(t, 0, 4)?;
    p = skip_ws(t, p);
    let c = *t.get(p)?;
    if !matches!(c, '.' | '-' | '/' | '년') {
        return None;
    }
    p = skip_ws(t, p + 1);
    for m_len in [2, 1] {
        let (m, p1) = match digits_at(t, p, m_len) {
            Some(v) => v,
            None => continue,
        };
        let p1 = skip_ws(t, p1);
        match t.get(p1) {
            Some(&c) if matches!(c, '.' | '-' | '/' | '월') => {}
            _ => continue,
        }
        let p2 = skip_ws(t, p1 + 1);
        for d_len in [2, 1] {
            let (d, p3) = match digits_at(t, p2, d_len) {
                Some(v) => v,
                None => continue,
            };
            if tail_accepts(t, p3) {
                return Some((y, m, d));
            }
        }
    }
    None
}

fn match_yymd(t: &[char]) -> Option<(i64, i64, i64)> {
    let (yy, mut p) = digits_at(t, 0, 2)?;
    p = skip_ws(t, p);
    if t.get(p) != Some(&'.') {
        return None;
    }
    p = skip_ws(t, p + 1);
    for m_len in [2, 1] {
        let (m, p1) = match digits_at(t, p, m_len) {
            Some(v) => v,
            None => continue,
        };
        let p1 = skip_ws(t, p1);
        if t.get(p1) != Some(&'.') {
            continue;
        }
        let p2 = skip_ws(t, p1 + 1);
        for d_len in [2, 1] {
            let (d, p3) = match digits_at(t, p2, d_len) {
                Some(v) => v,
                None => continue,
            };
            if tail_accepts(t, p3) {
                return Some((2000 + yy, m, d));
            }
        }
    }
    None
}

fn match_md(t: &[char]) -> Option<(i64, i64)> {
    for m_len in [2, 1] {
        let (m, p1) = match digits_at(t, 0, m_len) {
            Some(v) => v,
            None => continue,
        };
        let p1 = skip_ws(t, p1);
        if !matches!(t.get(p1), Some('.') | Some('/')) {
            continue;
        }
        let p2 = skip_ws(t, p1 + 1);
        for d_len in [2, 1] {
            let (d, p3) = match digits_at(t, p2, d_len) {
                Some(v) => v,
                None => continue,
            };
            if tail_accepts(t, p3) {
                return Some((m, d));
            }
        }
    }
    None
}

/// ref_year as Int / Float / Bad; the TypeError surfaces only if a comparison
/// actually evaluates against it (Python evaluates `2010 <= y` first).
enum RefYear {
    I(i64),
    F(f64),
    Bad,
}

fn ref_from(obj: &Bound<'_, PyAny>) -> RefYear {
    if let Ok(v) = obj.extract::<i64>() {
        RefYear::I(v)
    } else if let Ok(v) = obj.extract::<f64>() {
        RefYear::F(v)
    } else {
        RefYear::Bad
    }
}

fn in_window(y: i64, r: &RefYear) -> PyResult<bool> {
    if y < 2010 {
        return Ok(false);
    }
    match r {
        RefYear::I(v) => Ok(y <= *v),
        RefYear::F(v) => Ok((y as f64) <= *v),
        RefYear::Bad => Err(pyo3::exceptions::PyTypeError::new_err(
            "ref_year must be a number",
        )),
    }
}

/// Private copy of normalize_ledger_date for this crate (stays Python for others).
fn normalize_inner(s: &str, year_raw: &str, ref_year: &Bound<'_, PyAny>) -> PyResult<String> {
    let t: Vec<char> = s.chars().collect();
    let r = ref_from(ref_year);

    // m_dt: ^(\d{4})-(\d{2})-(\d{2}) — prefix only, no validation.
    if t.len() >= 10
        && t[0].is_ascii_digit()
        && t[1].is_ascii_digit()
        && t[2].is_ascii_digit()
        && t[3].is_ascii_digit()
        && t[4] == '-'
        && t[5].is_ascii_digit()
        && t[6].is_ascii_digit()
        && t[7] == '-'
        && t[8].is_ascii_digit()
        && t[9].is_ascii_digit()
    {
        let g1: String = t[0..4].iter().collect();
        let g2: String = t[5..7].iter().collect();
        let g3: String = t[8..10].iter().collect();
        return Ok(format!("{g1}-{g2}-{g3}"));
    }

    if let Some((y, m, d)) = match_ymd(&t) {
        if is_valid_date(y as i128, m, d)? {
            return Ok(format!("{y:04}-{m:02}-{d:02}"));
        }
        return Ok(s.to_string());
    }

    if let Some((y, m, d)) = match_yymd(&t) {
        if in_window(y, &r)? && is_valid_date(y as i128, m, d)? {
            return Ok(format!("{y:04}-{m:02}-{d:02}"));
        }
        return Ok(s.to_string());
    }

    // parse_py_int strips surrounding whitespace itself, like int().
    let sheet_year: Option<i128> = match parse_py_int(&year_raw) {
        Ok(v) => Some(v),
        Err(()) => None,
    };
    if let Some((m, d)) = match_md(&t) {
        if let Some(sy) = sheet_year {
            if sy != 0 && is_valid_date(sy, m, d)? {
                return Ok(format!("{year_raw}-{m:02}-{d:02}"));
            }
        }
    }

    let digits: String = t.iter().filter(|c| c.is_ascii_digit()).collect();
    let nd = digits.chars().count();
    if nd == 4 {
        let m = digits[0..2].parse::<i64>().unwrap();
        let d = digits[2..4].parse::<i64>().unwrap();
        if let Some(sy) = sheet_year {
            if sy != 0 && is_valid_date(sy, m, d)? {
                return Ok(format!("{year_raw}-{m:02}-{d:02}"));
            }
        }
    } else if nd == 6 {
        let y = 2000 + digits[0..2].parse::<i64>().unwrap();
        let m = digits[2..4].parse::<i64>().unwrap();
        let d = digits[4..6].parse::<i64>().unwrap();
        if in_window(y, &r)? && is_valid_date(y as i128, m, d)? {
            return Ok(format!("{y:04}-{m:02}-{d:02}"));
        }
    } else if nd == 8 {
        let y = digits[0..4].parse::<i64>().unwrap();
        let m = digits[4..6].parse::<i64>().unwrap();
        let d = digits[6..8].parse::<i64>().unwrap();
        if is_valid_date(y as i128, m, d)? {
            return Ok(format!("{y:04}-{m:02}-{d:02}"));
        }
    }
    Ok(s.to_string())
}

#[pyfunction]
#[allow(unused_variables)]
fn coerce_ledger_date(
    val: &Bound<'_, PyAny>,
    year_str: &Bound<'_, PyAny>,
    ref_year: &Bound<'_, PyAny>,
) -> PyResult<Option<String>> {
    // `if val is None: return ""`
    if val.is_none() {
        return Ok(Some(String::new()));
    }
    // `s = str(val).strip()`
    let raw: String = match val.extract::<String>() {
        Ok(s) => s,
        Err(_) => val.str()?.to_string(),
    };
    let s: String = raw
        .trim_matches(|c: char| NOSPACE.contains(&(c as u32)))
        .to_string();
    if s.is_empty() {
        return Ok(Some(String::new()));
    }
    let year_raw: String = year_str.str()?.to_string();
    let out = normalize_inner(&s, &year_raw, ref_year)?;
    // `_ISO_DATE_RE = ^(\d{4})-(\d{2})-(\d{2})$`
    let o: Vec<char> = out.chars().collect();
    let full = o.len() == 10
        && o[0].is_ascii_digit()
        && o[1].is_ascii_digit()
        && o[2].is_ascii_digit()
        && o[3].is_ascii_digit()
        && o[4] == '-'
        && o[5].is_ascii_digit()
        && o[6].is_ascii_digit()
        && o[7] == '-'
        && o[8].is_ascii_digit()
        && o[9].is_ascii_digit();
    if !full {
        return Ok(None);
    }
    let y: i64 = o[0..4].iter().collect::<String>().parse().unwrap();
    let m: i64 = o[5..7].iter().collect::<String>().parse().unwrap();
    let d: i64 = o[8..10].iter().collect::<String>().parse().unwrap();
    if !is_valid_date(y as i128, m, d)? {
        return Ok(None);
    }
    Ok(Some(out))
}

#[pymodule]
fn fa_extractors_ledger_dates_coerce_ledger_date(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(coerce_ledger_date, m)?)?;
    Ok(())
}
