//! Rust port of search.parse._expand_terms (scripts/search/parse.py:80).

use pyo3::prelude::*;
use pyo3::types::PyList;

const KOREAN_PARTICLES: &[&str] = &[
    "에서", "으로", "에게", "까지", "부터", "보다", "처럼", "을", "를", "이", "가", "은",
    "는", "의", "에", "로", "과", "와", "도", "만", "나", "이나",
];

fn char_len(s: &str) -> usize {
    s.chars().count()
}

fn strip_particle(word: &str) -> &str {
    if word.is_empty() {
        return word;
    }
    let wl = char_len(word);
    if wl <= 2 {
        return word;
    }
    for p in KOREAN_PARTICLES {
        let pl = char_len(p);
        if wl > pl + 1 && word.ends_with(p) {
            return &word[..word.len() - p.len()];
        }
    }
    word
}

fn synonym_variants(key: &str) -> &'static [&'static str] {
    match key {
        "딥페이크" => &["딥페이크","허위영상물","ai생성물","합성영상","합성","생성형ai","생성형","딥페이크성범죄"],
        "허위영상물" => &["허위영상물","딥페이크","ai생성물","합성영상","성적허위영상물"],
        "불법촬영물" => &["불법촬영물","불촬물","몰카","비동의촬영물","불법촬영","촬영물","성착취물"],
        "성착취물" => &["성착취물","아청물","불법촬영물","아동청소년","아동성착취물","착취물"],
        "아청물" => &["아청물","아동청소년","성착취물","아동성착취물","청소년성착취물"],
        "시정요구" => &["시정요구","접속차단","삭제","이용해지","자율규제","시정명령","차단"],
        "접속차단" => &["접속차단","시정요구","차단","삭제","이용해지"],
        "차단" => &["차단","접속차단","시정요구","삭제"],
        "삭제" => &["삭제","시정요구","접속차단","자율삭제"],
        "텔레그램" => &["텔레그램","telegram","자율규제","핫라인","소통채널","메신저"],
        "핫라인" => &["핫라인","자율규제","텔레그램","소통창구","신속연락"],
        "트위터" => &["트위터","엑스","x","twitter"],
        "엑스" => &["엑스","트위터","x","twitter"],
        "x" => &["엑스","트위터","x","twitter"],
        "대외기관" => &["대외기관","상급감독기관","방송미디어통신위원회","대외기관","위원회"],
        "상급감독기관" => &["상급감독기관","대외기관","대외기관","방송미디어통신위원회"],
        "대외기관" => &["대외기관","방송미디어통신위원회","상급감독기관","대외기관"],
        "심의위" => &["심의위","대외심의위원회","공공기관","심의위"],
        "대외심의위원회" => &["대외심의위원회","심의위","위원회","통신심의국"],
        "신속심의" => &["신속심의","24시간","패스트트랙","긴급심의","전자심의","상시심의"],
        "24시간" => &["24시간","신속심의","상시","교대근무","상시모니터링"],
        "적체" => &["적체","대기","계류","미처리","미결","지연"],
        "대기" => &["대기","적체","계류","미처리","미결"],
        "계류" => &["계류","적체","대기","미처리"],
        "소요시간" => &["소요시간","처리기간","신속심의","24시간","처리일수","평균소요"],
        "처리기간" => &["처리기간","소요시간","신속심의","24시간","처리일수"],
        "경찰" => &["경찰","수사의뢰","성평등부","수사기관","공조","국가수사본부","수사"],
        "수사의뢰" => &["수사의뢰","경찰","수사기관","공조","고발","수사협조"],
        "모니터링" => &["모니터링","모니터요원","자체인지","상시모니터링","감시"],
        "ip카메라" => &["ip카메라","ip캠","사생활","해킹","월패드"],
        "ip캠" => &["ip카메라","ip캠","사생활","해킹","월패드"],
        "그루밍" => &["그루밍","온라인그루밍","유인","아동유인"],
        "인력" => &["인력","정원","현원","교대근무","인원","모니터링단","증원"],
        "예산" => &["예산","사업비","출연금","기금","방발기금","집행내역"],
        "협의체" => &["협의체","플랫폼","업무협의","간담회","사업자"],
        "플랫폼" => &["플랫폼","부가통신사업자","해외사업자","글로벌사업자","협의체"],
        "통계" => &["통계","현황","실적","건수","추이","내역"],
        _ => &[],
    }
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

const NOSPACE: &[u32] = &[
    9, 10, 11, 12, 13, 28, 29, 30, 31, 32, 133, 160, 5760, 8192, 8193, 8194, 8195, 8196,
    8197, 8198, 8199, 8200, 8201, 8202, 8232, 8233, 8239, 8287, 12288,
];

#[inline]
fn is_py_space(c: char) -> bool {
    NOSPACE.contains(&(c as u32))
}

fn expand_owned(term: &str) -> Vec<String> {
    let key = py_lower(term.trim_matches(is_py_space));
    if key.is_empty() {
        return Vec::new();
    }
    let mut variants = vec![key];
    for s in synonym_variants(variants[0].as_str()) {
        if !variants.iter().any(|v| v == s) {
            variants.push(s.to_string());
        }
    }
    variants
}

#[pyfunction]
#[allow(unused_variables)]
fn _expand_terms(term: &Bound<'_, PyAny>, use_synonyms: bool) -> PyResult<Py<PyAny>> {
    let py = term.py();
    if !use_synonyms {
        return Ok(PyList::new(py, [term])?.into_any().unbind());
    }
    // `from search_synonyms import expand` always succeeds in the app; the
    // ImportError fallback is dead there, so the table above is authoritative.
    let s: String = term.extract().map_err(|_| {
        pyo3::exceptions::PyTypeError::new_err("expected str")
    })?;
    let mut variants = expand_owned(&s);
    let stem = strip_particle(&s).to_string();
    if !stem.is_empty() && stem != s {
        for v in expand_owned(&stem) {
            if !variants.contains(&v) {
                variants.push(v);
            }
        }
    }
    if variants.is_empty() {
        variants.push(s);
    }
    Ok(PyList::new(py, variants)?.into_any().unbind())
}

#[pymodule]
fn fa_search_parse__expand_terms(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(_expand_terms, m)?)?;
    Ok(())
}
