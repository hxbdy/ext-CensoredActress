"""拡張機能が使う要素だけを持つ模擬ページを、対象サイトのホスト名で返す (127.0.0.1:443)。"""
import http.server
import json
import ssl
import subprocess
import tempfile
import threading
from pathlib import Path

DLSITE_WORK = "https://www.dlsite.com/home/work/=/product_id/RJ0{}234.html"
RAKUTEN_ITEM = "https://item.rakuten.co.jp/shop/a/"
YAHOO_ITEM = "https://store.shopping.yahoo.co.jp/store/x.html"


def page(host, path, jan):
    if host == "www.dlsite.com":
        if "product_id" in path:
            return '<div><h1 id="work_name">作品</h1></div>'
        return "".join(f'<a href="{DLSITE_WORK.format(i)}">作品{i}</a> ' for i in range(5))
    if host == "video.dmm.co.jp":
        cards = "".join(
            f'<li><a data-e2eid="title" href="https://video.dmm.co.jp/av/content/?id=abc{i}">{"ベスト盤" if i % 2 else "通常"}{i}</a></li>'
            for i in range(4))
        return f'<div><div><select id="sort"><option>並び替え</option></select></div></div><ul>{cards}</ul>'
    if host == "search.rakuten.co.jp":
        return ('<div class="searchresultitem" data-card-type="item" data-track-price="100">'
                f'<a class="title-link--x" href="{RAKUTEN_ITEM}">商品</a></div>')
    if host == "shopping.yahoo.co.jp":
        item = {"janCode": jan, "price": 90, "url": YAHOO_ITEM, "name": "商品"}
        data = {"props": {"initialState": {"bff": {"searchResults": {"items": {
            "a": [{"type": "RESULT", "content": {"items": [item]}}]}}}}}}
        return (f'<a href="{YAHOO_ITEM}">商品</a>'
                f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>')
    if host in ("item.rakuten.co.jp", "store.shopping.yahoo.co.jp"):
        return f"<p>JANコード: {jan}</p>"
    return ""


def start(jan):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = ('<!doctype html><meta charset="utf-8"><title>模擬ページ</title><body>'
                    + page(self.headers["Host"], self.path, jan)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with tempfile.TemporaryDirectory() as tmp:
        key, cert = str(Path(tmp) / "key.pem"), str(Path(tmp) / "cert.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert,
                        "-days", "2", "-subj", "/CN=mock"], check=True, capture_output=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 443), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
