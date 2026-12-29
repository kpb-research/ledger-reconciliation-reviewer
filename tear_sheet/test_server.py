"""Loopback routing, file limits and exact saved replay."""
from http.client import HTTPConnection
import json
from pathlib import Path
import threading
import unittest

from engine import analyze, parse, MAX_FILE
from serve import Handler, Loopback


class LocalServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Loopback(("127.0.0.1", 0), Handler)
        cls.host = "127.0.0.1:"+str(cls.server.server_port)
        cls.thread = threading.Thread(target=cls.server.serve_forever, args=(0.02,))
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def request(self, method, path, body=b"", replace=None, repeat=None):
        c = HTTPConnection(self.host,timeout=3)
        headers = {"Host":self.host,"Origin":"http://"+self.host,"Content-Type":"application/json",
                   "Content-Length":str(len(body))}
        headers.update(replace or {})
        c.putrequest(method,path,skip_host=True)
        for key,value in headers.items():
            if value is not None:
                c.putheader(key,value)
        if repeat:
            c.putheader(repeat, headers[repeat])
        c.endheaders(body)
        response = c.getresponse()
        status, raw = response.status, response.read()
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy"))
        c.close()
        return status, raw

    def test_kit_document_only(self):
        referer = "http://127.0.0.1:14567/"
        nav = {"Origin":None, "Referer":referer, "Sec-Fetch-Site":"same-site",
               "Sec-Fetch-Mode":"navigate", "Sec-Fetch-Dest":"document", "Sec-Fetch-User":"?1"}
        self.assertEqual(self.request("GET", "/", replace=nav)[0], 403)
        self.server.kit_origin = referer
        self.addCleanup(delattr, self.server, "kit_origin")
        self.assertEqual(self.request("GET", "/", replace=nav)[0], 200)
        for name, value in (("Referer", None), ("Referer", "http://127.0.0.1:14568/"),
                            ("Origin", referer.rstrip("/")), ("Host", "localhost"),
                            ("Sec-Fetch-Site", "cross-site"), ("Sec-Fetch-User", None),
                            ("Sec-Fetch-Mode", "cors"), ("Sec-Fetch-Dest", "iframe")):
            self.assertEqual(self.request("GET", "/", replace={**nav, name:value})[0], 403, name)
        for name in ("Referer","Sec-Fetch-Site","Sec-Fetch-Mode","Host"):
            self.assertEqual(self.request("GET", "/", replace=nav, repeat=name)[0], 403, name)
        self.assertEqual(self.request("GET", "/app.js", replace=nav)[0], 403)
        self.assertEqual(self.request("POST", "/analyze", replace={**nav, "Origin":"http://"+self.host})[0], 403)

    def test_access(self):
        self.assertEqual(self.request("GET","/",replace={"Origin":None})[0],200)
        for path in ("/engine.py","/../ledger.py","/examples/../app.js","/app.js?x=1"):
            self.assertEqual(self.request("GET",path)[0],404)
        for key,value,code in (("Host","test.invalid",403),("Origin",None,403),
                               ("Origin","null",403),("Origin","http://localhost",403),
                               ("Sec-Fetch-Site","cross-site",403),("Transfer-Encoding","chunked",403),
                               ("Content-Type","text/plain",415),("Content-Length",str(MAX_FILE+1),413)):
            with self.subTest(key=key):
                self.assertEqual(self.request("POST","/analyze",b"{}",{key:value})[0],code)
        for key in ("Host","Origin","Content-Length","Content-Type"):
            self.assertGreaterEqual(self.request("POST","/analyze",b"{}",repeat=key)[0],400)
        self.assertEqual(self.request("POST","/analyze",b'{"x":1,"x":2}')[0],422)

    def test_floating_zero_download(self):
        facts = parse((Path(__file__).parent/"examples"/"equity.json").read_bytes())
        facts["annual_effective_rf"] = 0.0
        status, raw = self.request("POST","/analyze",json.dumps(facts).encode())
        self.assertEqual(status,200)
        packet = parse(raw)
        original = packet["download"].encode()
        self.assertEqual(analyze(parse(original)),analyze(facts))
        status, reopened = self.request("POST","/analyze",original)
        self.assertEqual(status,200)
        self.assertEqual(parse(reopened),packet)
