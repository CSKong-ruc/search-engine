"""Build a portable TF-IDF index or search it from a terminal."""
import argparse
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from crawler import crawl

HERE = Path(__file__).resolve().parent
DEMO = HERE / "demo" / "index.json"

# Forward maximum matching. Unknown Chinese characters stay searchable.
WORDS = """
搜索 引擎 检索 查询 网页 页面 网站 链接 网址 站点 入口 语料 正文 标题 文档 摘要 内容 文本 新闻
索引 倒排 排序 存储 数据 记录 列表 词条 词典 词表 词项 词语 词频 词数 词组 权重 关键 关键词
向量 空间 余弦 相似度 相关性 夹角 方向 长度 距离 分数 计算 结果 排名 命中 匹配 模型
爬虫 抓取 下载 请求 访问 规则 队列 地址 多线程 线程 并发 限速 重定向 超时 过滤 站内 解析 标签
中文 英文 汉字 分词 切分 字符 停用词 标点 短语 歧义 上下文 语言 自然 处理 脚本 编码
示例 例子 数据库 合并 合集 交集 并集 速度 候选 查找 位置 相同 信息 频率 统计 常见 稀有
精度 准确率 精确率 召回率 测试 集合 评估 评价 指标 比例 优化 误差 漏掉 正确 相关 推荐
重复 去重 内容 指纹 比较 相邻 相似 哈希 增量 更新 删除 添加 重建 缓存 版本 存在 变化
高亮 显示 预览 原文 可见 安全 选择 保护 公开 范围 设置 生成 特征 建立 检查 限制
""".split()
STOP = """
的 了 这 与 和 及 是 在 为 就 把 也 很 都 到 对 而 将 从 只 会 被 再 能 给 让 用 等
一 个 或 地 得 吗 呢 啊 我 你 它 他 她 中 有 还 可 更 但 并 要 做 来 后 时 比 先 再
可以 一个 如何 什么 为什么 我们 这个 那个 以及 没有 如果 这些 通过 进行 需要 哪些 一些
a an and are as at by for from in is it of on or that the this to was with
""".split()
LEXICON = sorted(set(WORDS + STOP))
DICTIONARY = set(LEXICON)
IGNORED = set(STOP)
LONGEST = max(map(len, LEXICON))


def tokenize(text, dictionary=DICTIONARY, ignored=IGNORED, longest=LONGEST):
    text = unicodedata.normalize("NFKC", text).lower()
    for chunk in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text):
        if chunk.isascii():
            if chunk not in ignored:
                yield chunk
            continue
        pos = 0
        while pos < len(chunk):
            end = min(pos + longest, len(chunk))
            while end > pos + 1 and chunk[pos:end] not in dictionary:
                end -= 1
            word = chunk[pos:end]
            if word not in ignored:
                yield word
            pos = end


def unit_vector(counts, idf):
    weights = {t: (1 + math.log(n)) * idf[t] for t, n in counts.items() if t in idf}
    length = math.sqrt(sum(w * w for w in weights.values()))
    return {t: w / length for t, w in weights.items()}


def build_index(docs):
    if not isinstance(docs, list) or not docs:
        raise ValueError("没有可索引的文档。")
    counts = []
    df = Counter()
    for doc in docs:
        if not isinstance(doc, dict) or not all(isinstance(doc.get(k), str) for k in ("title", "text")):
            raise ValueError("每篇文档必须包含字符串 title 和 text。")
        terms = Counter(tokenize(doc["title"] + " " + doc["text"]))
        counts.append(terms)
        df.update(terms.keys())
    idf = {t: 1 + math.log((1 + len(docs)) / (1 + df[t])) for t in sorted(df)}
    postings = defaultdict(list)
    for i, terms in enumerate(counts):
        for term, weight in unit_vector(terms, idf).items():
            postings[term].append([i, weight])
    return {"docs": docs, "lexicon": LEXICON, "stop": sorted(IGNORED),
            "idf": idf, "postings": dict(postings)}


def search(index, query):
    scores = defaultdict(float)
    dictionary = set(index["lexicon"])
    terms = tokenize(query, dictionary, set(index["stop"]), max(map(len, dictionary)))
    vector = unit_vector(Counter(terms), index["idf"])
    for term, weight in vector.items():
        for doc_id, value in index["postings"][term]:
            scores[doc_id] += value * weight
    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main():
    parser = argparse.ArgumentParser(description="中文全文检索")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="构建 JSON 索引")
    source = build.add_mutually_exclusive_group()
    source.add_argument("--source", type=Path, help="本地文档数组，默认读取 sample.json")
    source.add_argument("--crawl", metavar="URL", help="仅抓取有权访问的站点")
    build.add_argument("--limit", type=int, default=30)
    build.add_argument("--depth", type=int, default=2)
    build.add_argument("--workers", type=int, default=4)
    build.add_argument("--delay", type=float, default=1)
    build.add_argument("--output", type=Path)
    find = commands.add_parser("search", help="按余弦相似度查询")
    find.add_argument("query")
    find.add_argument("--index", type=Path, default=DEMO)
    args = parser.parse_args()
    try:
        if args.command == "build":
            if args.crawl:
                docs = crawl(args.crawl, args.limit, args.depth, args.workers, args.delay)
            else:
                docs = read_json(args.source or HERE / "sample.json")
            index = build_index(docs)
            target = args.output or (Path("local-index.json") if args.source or args.crawl else DEMO)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")) + "\n",
                              encoding="utf-8", newline="\n")
            print(f"文档 {len(docs)} 篇，词表 {len(index['idf'])} 项，已生成 {target.name}")
        else:
            index = read_json(args.index)
            hits = search(index, args.query)
            for doc_id, score in hits:
                print(f"{score:.4f}  {index['docs'][doc_id]['title']}")
            if not hits:
                print("没有匹配结果。")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
