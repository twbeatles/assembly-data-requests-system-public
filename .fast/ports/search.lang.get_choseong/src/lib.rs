//! Rust port of search.lang.get_choseong (scripts/search/lang.py:123).

use pyo3::prelude::*;

// Same measured set as the score_row port (scripts/search/lang.py NOSPACE_CODEPOINTS).
const NOSPACE: &[u32] = &[
    9, 10, 11, 12, 13, 28, 29, 30, 31, 32, 133, 160, 5760, 8192, 8193, 8194, 8195, 8196,
    8197, 8198, 8199, 8200, 8201, 8202, 8232, 8233, 8239, 8287, 12288,
];

#[inline]
fn is_py_space(c: char) -> bool {
    NOSPACE.contains(&(c as u32))
}

const CHOSEONG_LIST: [char; 19] = [
    'ㄱ', 'ㄲ', 'ㄴ', 'ㄷ', 'ㄸ', 'ㄹ', 'ㅁ', 'ㅂ', 'ㅃ', 'ㅅ', 'ㅆ', 'ㅇ', 'ㅈ', 'ㅉ', 'ㅊ',
    'ㅋ', 'ㅌ', 'ㅍ', 'ㅎ',
];

#[pyfunction]
#[allow(unused_variables)]
fn get_choseong(text: &Bound<'_, PyAny>) -> PyResult<String> {
    // `str(text or "")`
    let s: String = if !text.is_truthy()? {
        String::new()
    } else if let Ok(s) = text.extract::<String>() {
        s
    } else {
        text.str()?.to_string()
    };
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        let code = ch as u32;
        if (0xAC00..=0xD7A3).contains(&code) {
            out.push(CHOSEONG_LIST[((code - 0xAC00) / (21 * 28)) as usize]);
        } else if !is_py_space(ch) {
            out.push(ch);
        }
    }
    Ok(out)
}

#[pymodule]
fn fa_search_lang_get_choseong(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(get_choseong, m)?)?;
    Ok(())
}
