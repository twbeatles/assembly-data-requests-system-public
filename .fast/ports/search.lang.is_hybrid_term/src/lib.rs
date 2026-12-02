//! Rust port of search.lang.is_hybrid_term (scripts/search/lang.py:134).

use pyo3::prelude::*;

#[inline]
fn is_jamo(c: char) -> bool {
    ('\u{3131}'..='\u{314E}').contains(&c)
}

fn py_lower(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        for l in c.to_lowercase() {
            out.push(l);
        }
    }
    out
}

#[pyfunction]
#[allow(unused_variables)]
fn is_hybrid_term(term: &Bound<'_, PyAny>) -> PyResult<bool> {
    // `lower = str(term or "").lower()`
    let raw: String = if !term.is_truthy()? {
        String::new()
    } else if let Ok(s) = term.extract::<String>() {
        s
    } else {
        term.str()?.to_string()
    };
    let lower = py_lower(&raw);
    Ok(!lower.is_empty()
        && lower.chars().any(is_jamo)
        && !lower.chars().all(is_jamo))
}

#[pymodule]
fn fa_search_lang_is_hybrid_term(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(is_hybrid_term, m)?)?;
    Ok(())
}
