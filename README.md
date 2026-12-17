# 搜索引擎设计

根据简历中 2022 年的「搜索引擎设计」项目描述重新实现。这里的代码、12 篇示例文章和测试数据均为本次新写，未使用当年的源码、爬取记录或运行结果。

[体验网页版](https://cskong-ruc.github.io/projects/search-engine/demo/) · [查看示例文档](sample.json) · [查看测试](test_search.py)

## 获取代码

从[独立仓库](https://github.com/CSKong-ruc/search-engine)克隆项目。下文的命令均在项目根目录执行。

```sh
git clone https://github.com/CSKong-ruc/search-engine.git
cd search-engine
```

## 快速体验

- **直接离线使用**　用较新的 Chrome、Edge、Firefox 或 Safari 打开 `demo/index.html`，点击「载入索引」，选择同一目录下的 `index.json`。浏览器只在本机读取文件。
- **本地网站**　进入本项目目录，使用 Python 3.10 或更高版本运行以下命令。项目只使用标准库，无需安装依赖。

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory demo
```

访问 [本机演示页](http://127.0.0.1:8000/)，页面会自动读取相对路径下的索引。按 Ctrl+C 停止服务。用 GitHub Pages 等静态站点托管时，保留 `demo/` 内四个文件的相对位置即可。

试搜「倒排索引」。示例库返回 4 篇文档，首篇为《倒排索引如何缩小查找范围？》，余弦相似度约为 0.2424。点击标题可展开正文，查询词在标题、摘要和正文中高亮。清空输入框会恢复全部文章。

## 构建、查询和测试

在项目目录执行以下命令。第一行用 `sample.json` 重新生成 `demo/index.json`。第二行直接查询磁盘上的索引。

```sh
python search.py build
python search.py search "倒排索引"
python -m unittest -v
```

测试会短暂启动只绑定到本机回环地址的 HTTP 站点，使用自编页面检查同源限制、请求间隔、抓取上限、重定向、robots 规则、HTTP 429 和网页正文提取。其余测试检查分词、倒排表、余弦分数和演示索引能否由示例数据重新生成。测试无需访问互联网。

### 使用自己的文档

准备 UTF-8 编码的 JSON 数组。每一项必须有字符串字段 `title` 和 `text`，也可以提供分类 `topic`、公开原文链接 `url`。格式与 [sample.json](sample.json) 相同。

```sh
python search.py build --source articles.json
python search.py search "中文分词" --index local-index.json
```

自定义数据默认输出到当前目录的 `local-index.json`。打开演示页后可通过「载入索引」切换到它。刷新页面后需重新选择。也可以用 `--output` 指定目标文件。**索引包含完整正文和链接**，请勿将私有文档生成的索引提交或部署到公开网站。

### 在本机体验爬虫

先启动上面的本地网站，在另一个终端运行以下两条命令。演示首页是静态页面外壳，爬虫可以读到页面标题、搜索控件和检索原理。12 篇示例文章由浏览器从 JSON 加载，完整示例库由 `python search.py build` 构建。

```sh
python search.py build --crawl http://127.0.0.1:8000/ --limit 3 --depth 1 --workers 2 --delay 1
python search.py search "检索" --index local-index.json
```

更换入口前，请确认站点允许采集、存储和使用这些内容。爬虫仅用于小型、经授权的静态 HTML 站点。

| 参数 | 默认值 | 约束 |
| --- | ---: | --- |
| `--limit` | 30 | 页面请求预算为 1 到 500，含起始页及失败请求，另取一次 robots.txt |
| `--depth` | 2 | 广度优先遍历，起始页深度为 0，最高 8 |
| `--workers` | 4 | 1 到 8 个线程，共享请求间隔 |
| `--delay` | 1 | 两次请求启动之间的最短秒数，可选 0.05 到 60 秒 |

`crawler.py` 只跟随同协议、同主机、同端口的 HTTP(S) 链接。它移除片段并去重，跳过重定向、带查询参数的链接和含用户信息的地址。单次网络操作超时为 8 秒，每个响应最多读取 1 MiB 正文外加一个长度检查字节。它只收录静态 HTML，不执行网页脚本。

爬虫使用 `NotebookSearch/1.0`。它先取站点根目录的 robots.txt，优先使用指定代理组，其次使用通配组。支持 Allow、Disallow、星号通配、末尾美元符号，按最长匹配选规则。访问间隔取配置值、Crawl-delay 和 Request-rate 折算秒数中的最大值。robots.txt 返回 404 或 410 时视为未提供规则，读取失败或间隔超出支持范围时停止。页面返回 429 或 503 后停止发起新请求。页面级 noindex、nofollow、链接级 nofollow 也会影响收录和跟随行为。该解析器覆盖常用指令，遇到特殊规则应先人工确认。

## 检索过程

1. 标题和正文按相同权重拼接。对文本做 Unicode NFKC 规范化和小写转换，对基本汉字及扩展 A 使用词典正向最长匹配，未登录字逐字保留，英文与数字按连续串切分，过滤停用词。可在 `search.py` 调整词典和停用词后重建索引。
2. 全局词表用 `idf` 对象的键表示。设语料共有 N 篇文档，某词出现在 df 篇文档中，在当前文档出现 tf 次。对出现的词计算权重，未出现的词权重为零。

   ```text
   idf = 1 + ln((N + 1) / (df + 1))
   weight = (1 + ln(tf)) × idf
   ```

3. 每篇文档的权重向量经 L2 归一化，按词项写入 `postings`。每条记录保存文档编号和归一化权重。索引也保存词典、停用词及显示所需的正文。
4. 命令行和浏览器使用同一份索引。查询向量只保留全局词表中的词，按相同公式归一化。遍历命中词的倒排列表，累加对应分量乘积得到余弦相似度。高分在前，同分时文档编号小的在前。

这种方法适合展示小型文本库的关键词检索。分词质量依赖词典，不做语义扩展或短语位置匹配。浏览器一次载入全部索引，较大语料需要另外设计存储和分批查询。
