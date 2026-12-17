"use strict";

const $ = id => document.getElementById(id);
const pageSize = 6;
let index, dictionary, ignored, longest;
let hits = [], selected = new Set(), current = 0;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

// Match the tokenizer in search.py, retaining offsets for highlighted snippets.
function* tokenize(text) {
  const normalized = text.normalize("NFKC").toLowerCase();
  for (const match of normalized.matchAll(/[a-z0-9]+|[\u3400-\u9fff]+/g)) {
    const chunk = match[0];
    const ascii = /^[a-z0-9]/.test(chunk);
    let start = 0;
    while (start < chunk.length) {
      let end = ascii ? chunk.length : Math.min(start + longest, chunk.length);
      while (!ascii && end > start + 1 && !dictionary.has(chunk.slice(start, end))) end--;
      const term = chunk.slice(start, end);
      if (!ignored.has(term)) yield { term, start: match.index + start, end: match.index + end };
      start = end;
    }
  }
}

function rank(query) {
  const counts = new Map();
  for (const {term} of tokenize(query)) {
    if (Object.hasOwn(index.idf, term)) counts.set(term, (counts.get(term) || 0) + 1);
  }
  selected = new Set(counts.keys());
  const weights = [];
  let squared = 0;
  for (const [term, n] of counts) {
    const weight = (1 + Math.log(n)) * index.idf[term];
    squared += weight * weight;
    weights.push([term, weight]);
  }
  const norm = Math.sqrt(squared);
  const scores = new Map();
  for (const [term, weight] of weights) {
    for (const [id, value] of index.postings[term]) {
      scores.set(id, (scores.get(id) || 0) + value * (weight / norm));
    }
  }
  return [...scores].sort((a, b) => b[1] - a[1] || a[0] - b[0]);
}

function highlight(node, text, preview = false) {
  // Compatibility characters can expand during normalization. Keep offsets aligned.
  const normalized = text.normalize("NFKC").toLowerCase();
  if (normalized.length !== text.length) text = normalized;
  const spans = [];
  if (selected.size) {
    for (const token of tokenize(text)) {
      if (selected.has(token.term)) spans.push(token);
    }
  }
  const start = preview && spans.length ? Math.max(0, spans[0].start - 25) : 0;
  const end = preview ? Math.min(start + 88, text.length) : text.length;
  let position = start;
  if (start) node.append("…");
  for (const span of spans) {
    if (span.start >= end) break;
    if (span.end <= start) continue;
    node.append(text.slice(position, span.start), element("mark", text.slice(span.start, span.end)));
    position = span.end;
  }
  node.append(text.slice(position, end));
  if (end < text.length) node.append("…");
}

function result([id, score]) {
  const doc = index.docs[id];
  const details = element("details");
  const summary = element("summary");
  const meta = element("span", "", "meta");
  const url = doc.url && URL.canParse(doc.url) ? new URL(doc.url) : null;
  const linkable = url && ["https:", "http:"].includes(url.protocol) && !url.username && !url.password;
  meta.append(element("span", doc.topic || (linkable ? url.host : "文档 " + (id + 1)), "topic"));
  if (score !== null) meta.append(element("span", "余弦相似度 " + score.toFixed(4)));
  const title = element("span", "", "title");
  const snippet = element("span", "", "snippet");
  highlight(title, doc.title);
  highlight(snippet, doc.text, true);
  summary.append(meta, title, snippet);
  details.append(summary);
  details.addEventListener("toggle", () => {
    if (!details.open || details.querySelector("p")) return;
    const body = element("p");
    highlight(body, doc.text);
    details.append(body);
    if (linkable) {
      const link = element("a", "访问原文 ↗");
      link.href = url.href;
      link.rel = "noreferrer noopener";
      link.target = "_blank";
      details.append(link);
    }
  });
  return details;
}

function render(page) {
  current = page;
  const pages = Math.ceil(hits.length / pageSize);
  $("results").replaceChildren(...hits.slice(page * pageSize, (page + 1) * pageSize).map(result));
  if (!hits.length) $("results").append(element("p", "没有匹配的文档，试试更短的关键词。"));
  $("pager").hidden = pages <= 1;
  $("page").textContent = (page + 1) + " / " + pages;
  $("prev").disabled = page === 0;
  $("next").disabled = page + 1 >= pages;
}

function search() {
  if (!index) return;
  const query = $("q").value.trim();
  selected.clear();
  hits = query ? rank(query) : index.docs.map((_, i) => [i, null]);
  $("status").textContent = query ? "找到 " + hits.length + " 篇文档" : "全部文档";
  $("order").textContent = query ? "按相关度排序" : index.docs.length + " 篇 · " + Object.keys(index.idf).length + " 个词项";
  render(0);
}

function install(data) {
  if (!Array.isArray(data.docs) || !data.docs.length || !data.docs.every(d =>
    typeof d.title === "string" && typeof d.text === "string") ||
    !data.idf || !data.postings || !Array.isArray(data.lexicon) || !Array.isArray(data.stop)) {
    throw new Error("索引结构不完整");
  }
  const terms = Object.keys(data.idf);
  for (const term of terms) {
    if (!(data.idf[term] > 0) || !Array.isArray(data.postings[term]) ||
        !data.postings[term].every(([i, weight]) => Number.isInteger(i) && data.docs[i] && weight > 0))
      throw new Error("词项或文档编号有误");
  }
  index = data;
  dictionary = new Set(data.lexicon);
  ignored = new Set(data.stop);
  longest = data.lexicon.reduce((n, w) => Math.max(n, w.length), 1);
  $("size").textContent = data.docs.length + " 篇文档 · " + terms.length + " 个词项";
  $("suggestions").replaceChildren();
  const examples = ["倒排索引", "中文分词", "余弦相似度", "网页爬虫"].filter(q =>
    [...tokenize(q)].every(({term}) => Object.hasOwn(index.idf, term)));
  if (examples.length) $("suggestions").append(element("span", "试试"));
  for (const q of examples) {
    const button = element("button", q);
    button.onclick = () => { $("q").value = q; search(); };
    $("suggestions").append(button);
  }
  $("error").textContent = "";
  $("submit").disabled = false;
  search();
}

document.querySelector("form").onsubmit = event => { event.preventDefault(); search(); };
$("q").oninput = () => { if (!$("q").value) search(); };
for (const [id, step] of [["prev", -1], ["next", 1]]) {
  $(id).onclick = () => {
    render(current + step);
    $("status").scrollIntoView({block: "start"});
    $("results").querySelector("summary")?.focus({preventScroll: true});
  };
}
$("about").onclick = () => document.querySelector("dialog").showModal();
$("close").onclick = () => document.querySelector("dialog").close();
$("load").onclick = () => $("picker").click();
$("picker").onchange = async event => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    install(JSON.parse(await file.text()));
  } catch {
    $("error").textContent = "无法读取这个文件，请选择由本项目生成的 JSON 索引。";
  }
  event.target.value = "";
};

async function start() {
  if (location.protocol === "file:") {
    $("status").textContent = "请点击“载入索引”，选择同目录下的 index.json。";
    return;
  }
  try {
    const response = await fetch("./index.json");
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (!index) install(data);
  } catch {
    if (!index) $("status").textContent = "默认索引读取失败，请手动载入 index.json。";
  }
}
start();
