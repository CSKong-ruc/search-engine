"""Run against the bundled corpus and an ephemeral loopback HTTP fixture."""
import json
import math
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from crawler import Robots, crawl, normalize
from search import DEMO, HERE, build_index, read_json, search, tokenize


class RetrievalTests(unittest.TestCase):
    def test_tokenizer(self):
        text = "中文分词的ＴＦ－ＩＤＦ，以及Python 3。"
        self.assertEqual(list(tokenize(text)), ["中文", "分词", "tf", "idf", "python", "3"])

    def test_cosine(self):
        index = build_index([{"title": "", "text": "甲 乙 乙"},
                             {"title": "", "text": "甲"},
                             {"title": "", "text": "丙"}])
        a, b = 1 + math.log(4/3), (1 + math.log(2)) * (1 + math.log(4/2))
        self.assertAlmostEqual(index["idf"]["甲"], a)
        self.assertEqual(len(index["postings"]["乙"]), 1)
        hits = search(index, "甲")
        self.assertEqual(hits[0], (1, 1.0))
        self.assertAlmostEqual(hits[1][1], a / math.hypot(a, b))
        self.assertAlmostEqual(search(index, "甲 乙 乙")[0][1], 1.0)
        self.assertEqual(search(index, "的 the"), [])
        self.assertEqual(search(index, "unknown"), [])

    def test_snapshot(self):
        index = read_json(DEMO)
        self.assertEqual(index, build_index(read_json(HERE / "sample.json")))
        self.assertEqual([i for i, _ in search(index, "倒排索引")], [0, 11, 6, 1])
        self.assertEqual(search(index, "中文分词")[0][0], 1)

    def test_normalization(self):
        self.assertEqual(normalize("https://Site.invalid:443/a#section"), "https://site.invalid/a")
        self.assertEqual(normalize("../b", "https://site.invalid/a/c"), "https://site.invalid/b")
        for url in ["file:///test", "https://site.invalid/x?q=1", "https://site.invalid/%2e%2e/y",
                    "http://site.invalid/a%2fb", "javascript:alert(1)"]:
            self.assertIsNone(normalize(url))

    def test_robots(self):
        policy = Robots("User-agent: *\nDisallow: /\nUser-agent: NotebookSearch\n"
                        "Disallow: /test/*\nAllow: /test/page$\nRequest-rate: 2/5\n")
        self.assertTrue(policy.allowed("/home"))
        self.assertTrue(policy.allowed("/test/page"))
        self.assertFalse(policy.allowed("/test/page2"))
        self.assertEqual(policy.delay, 2.5)


class Site(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.requests.append((self.path, time.monotonic()))
        if self.path in ("/one", "/two"):
            time.sleep(0.2)  # Slower than the interval, so workers can overlap.
        status, body, headers = self.server.pages.get(self.path, (404, "", {}))
        self.send_response(status)
        content_type = "text/plain" if self.path == "/robots.txt" else "text/html"
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body.encode())


class CrawlTests(unittest.TestCase):
    def setUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.root = f"http://127.0.0.1:{server.server_port}/"
        self.requests = server.requests = []
        self.pages = server.pages = {
            "/robots.txt": (200, "User-agent: *\nDisallow: /private\nCrawl-delay: 0.08", {}),
            "/": (200, """<title>站点</title><nav>广告</nav><script>脚本</script><p>首页</p>
                <a href="/one#first">甲</a><a href="one#second">甲</a><a href="/two">乙</a>
                <a href="/private">丙</a><a href="?q=1">丁</a><a rel="nofollow" href="/never">戊</a>
                <a href="/redirect">己</a><a href="/skip">庚</a><a href="/hidden">辛</a>
                <a href="//localhost:1/out">壬</a>""", {}),
            "/one": (200, "<title>甲</title><p>中文<b>分词</b></p><a href='/leaf'>下一篇</a>", {}),
            "/two": (200, "<title>乙</title><meta name='robots' content='nofollow'>正文<a href='/stop'>链接</a>", {}),
            "/leaf": (200, "<p>最后一页</p>", {}),
            "/redirect": (302, "", {"Location": "/private"}),
            "/skip": (200, "跳过", {"X-Robots-Tag": "noindex"}),
            "/hidden": (200, "<meta name='robots' content='none'>隐藏", {}),
        }
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def test_site_to_search(self):
        docs = crawl(self.root, delay=0.05)
        self.assertEqual(len(docs), 4)
        self.assertNotIn("广告", docs[0]["text"])
        self.assertNotIn("脚本", docs[0]["text"])
        self.assertEqual(docs[1]["title"], "甲")
        self.assertEqual(docs[-1]["url"], self.root + "leaf")
        expected = ["/robots.txt", "/", "/one", "/two", "/redirect", "/skip", "/hidden", "/leaf"]
        self.assertCountEqual([p for p, _ in self.requests], expected)
        times = [t for _, t in self.requests]
        self.assertGreater(min(y - x for x, y in zip(times, times[1:])), 0.05)
        index = json.loads(json.dumps(build_index(docs)))
        self.assertEqual(search(index, "中文分词")[0][0], 1)

    def test_bounds(self):
        self.assertEqual(len(crawl(self.root, depth=0, delay=0.05)), 1)
        self.assertEqual(len(crawl(self.root, limit=2, delay=0.05)), 2)

    def test_refuse(self):
        with self.assertRaises(ValueError):
            crawl(self.root + "private")
        self.pages["/robots.txt"] = (403, "", {})
        with self.assertRaises(ValueError):
            crawl(self.root)
        self.assertEqual([p for p, _ in self.requests], ["/robots.txt", "/robots.txt"])

    def test_throttle_response(self):
        self.pages["/one"] = (429, "", {})
        with self.assertRaisesRegex(ValueError, "429"):
            crawl(self.root, workers=1, delay=0.05)
        self.assertEqual([p for p, _ in self.requests], ["/robots.txt", "/", "/one"])


if __name__ == "__main__":
    unittest.main()
