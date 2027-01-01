#!/usr/bin/env python3
"""このリポジトリの拡張機能をブラウザに読み込み、動作を確認する。

使い方: python .github/monitor/monitor.py chrome          実サイトで確認 (chrome / edge / firefox)
        python .github/monitor/monitor.py chrome --mock   模擬ページで確認 (サイトには接続しない)
結果:   monitor-out/result-live.md, result-mock.md と、失敗時の画面 (*.png)

模擬ページ (mock_site.py) は拡張機能のコードの不具合を見つけるためのもの。
サイト側の変更で動かなくなったことは、実サイトでの確認でしか分からない。
確認内容はリポジトリ名で決まる (下の CHECKS)。

判定
  OK          正常
  NG          拡張機能が期待どおりに動いていない
  BLOCKED     サイト側の制限などで対象ページを確認できない (拡張機能の良否は不明)
  UNSUPPORTED manifest.json がそのブラウザに対応していない

リンクは href を読むだけで、アフィリエイトリンクはクリックしない。
"""
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "monitor-out"
# 商品が見つからなくなったら入れ替える (新品が両サイトで売られている商品のJAN)
JANS = ["4902370548495", "4901777018686", "4902102072618"]
MOCK = "--mock" in sys.argv
WAIT = 10 if MOCK else 30
RESOLVE = "127.0.0.1" if MOCK else None


class Blocked(Exception):
    pass


class Broken(Exception):
    pass


# ---------- 拡張機能の準備 ----------

def package(src, browser, work):
    """リリース用zipと同じ規則で、ブラウザ別の manifest に変換したフォルダを作る。"""
    dest = work / "extension"
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".*", "*.md", "monitor-out", "dist"))
    path = dest / "manifest.json"
    m = json.loads(path.read_text(encoding="utf-8-sig"))
    bg = m.get("background") or {}
    if browser == "firefox":
        if "service_worker" in bg and "scripts" not in bg:
            return None, m["version"]
        bg.pop("service_worker", None)
    else:
        m.pop("browser_specific_settings", None)
        if "service_worker" in bg:
            bg.pop("scripts", None)
    path.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    return dest, m["version"]


def start(browser):
    if browser == "firefox":
        o = webdriver.FirefoxOptions()
        o.set_preference("intl.accept_languages", "ja,en")
        if RESOLVE:
            o.set_preference("network.dns.forceResolve", RESOLVE)
            o.set_preference("network.proxy.type", 0)
            o.accept_insecure_certs = True
        d = webdriver.Firefox(options=o)
    else:
        chrome = browser == "chrome"
        o = webdriver.ChromeOptions() if chrome else webdriver.EdgeOptions()
        o.enable_bidi = True
        o.enable_webextensions = True  # 製品版 Chrome は --load-extension が使えないため BiDi で入れる
        o.add_argument("--lang=ja")
        o.add_argument("--no-first-run")
        if os.environ.get("EXTMON_NO_SANDBOX"):
            o.add_argument("--no-sandbox")
        if RESOLVE:
            o.add_argument(f"--host-resolver-rules=MAP * {RESOLVE}")
            o.add_argument("--no-proxy-server")
            o.add_argument("--ignore-certificate-errors")
        log = str(OUT / f"{browser}-driver.log")
        if chrome:
            d = webdriver.Chrome(options=o, service=webdriver.ChromeService(log_output=log, service_args=["--verbose"]))
        else:
            d = webdriver.Edge(options=o, service=webdriver.EdgeService(log_output=log, service_args=["--verbose"]))
    d.set_page_load_timeout(60)
    d.set_window_size(1400, 1000)
    return d


def install(d, browser, path):
    if browser == "firefox":
        d.install_addon(str(path), temporary=True)
    else:
        d.webextension.install(path=str(path))
    time.sleep(2)


# ---------- 共通 ----------

def until(d, js, *args, timeout=None):
    """js が真になるまで待ち、最後の値を返す。"""
    end = time.time() + (timeout or WAIT)
    while True:
        value = d.execute_script(js, *args)
        if value or time.time() > end:
            return value
        time.sleep(0.5)


def where(d):
    return f"表示されたページ: {d.title[:60]!r} {d.current_url[:120]}"


# ---------- 確認内容 ----------

def click(d, button):
    """実際のマウス操作と同じ方法で押す。"""
    d.execute_script("arguments[0].scrollIntoView({block:'center'})", button)
    time.sleep(0.5)
    button.click()


# DLsite

def open_dlsite_top(d):
    d.get("https://www.dlsite.com/home/")
    if not until(d, "return !!document.querySelector('a[href*=\"/product_id/\"],a[href^=\"https://dlaf.jp/\"]')"):
        raise Blocked("作品リンクがページにありません。" + where(d))
    time.sleep(3)


def open_dlsite_work(d):
    open_dlsite_top(d)
    pid = d.execute_script("""for(const a of document.querySelectorAll('a[href]')){
      const m=a.href.match(/\\/(?:product_id|id)\\/(RJ\\d+)\\.html/i); if(m) return m[1].toUpperCase();} return null;""")
    if not pid:
        raise Blocked("確認に使う作品が見つかりません。" + where(d))
    d.get(f"https://www.dlsite.com/home/work/=/product_id/{pid}.html")
    if not until(d, "return !!document.getElementById('work_name')"):
        raise Blocked("作品名の要素がありません (ページ構造の変更か、アクセス制限)。" + where(d))
    until(d, "return document.querySelectorAll('.dlsite-title-copy-button').length===2", timeout=10)
    time.sleep(2)  # ページの再描画で消えないことも見る
    return pid, d.find_elements(By.CSS_SELECTOR, ".dlsite-title-copy-button")


def dlsite_display(d):
    pid, buttons = open_dlsite_work(d)
    shown = [b for b in buttons if b.is_displayed()]
    if len(shown) != 2:
        raise Broken(f"コピーボタンが2個ではなく{len(shown)}個です ({pid})")
    return f"作品名の横にコピーボタン2個を表示 ({pid})"


def dlsite_button(d):
    pid, buttons = open_dlsite_work(d)
    if len(buttons) != 2:
        raise Broken(f"押すボタンがそろっていません ({len(buttons)}個、{pid})")
    for b in buttons:
        label = b.get_attribute("title")
        click(d, b)
        # コピーに成功するとアイコンが1秒間緑になる
        if not until(d, "return arguments[0].style.color==='rgb(0, 204, 102)'", b, timeout=1):
            raise Broken(f"「{label}」を押してもコピー成功の表示になりません")
    return f"作品IDとタイトルのコピーボタンを押し、両方コピー成功 ({pid})"


def dlsite_link(d):
    open_dlsite_top(d)
    r = d.execute_script("""const a=[...document.querySelectorAll('a[href]')].map(x=>x.href);
      return {ok:a.filter(h=>/^https:\\/\\/dlaf\\.jp\\/.*\\/aid\\/hxbdy541\\/id\\/[A-Z]{2}\\d+\\.html$/.test(h)).length,
              raw:a.filter(h=>/\\/product_id\\/[A-Z]{2}\\d+\\.html/i.test(h)).length};""")
    return links_result(r)


def links_result(r):
    if r["raw"] or not r["ok"]:
        raise Broken(f"変わっていない作品リンクが{r['raw']}件あります (変換済み{r['ok']}件)")
    return f"作品リンク{r['ok']}件がすべてアフィリエイトリンクに変化"


# DMM

def open_dmm_list(d):
    d.get("https://video.dmm.co.jp/av/list/")
    if "age_check" in d.current_url:
        d.execute_script("""const a=[...document.querySelectorAll('a')].find(x=>x.textContent.trim()==='はい'); if(a) a.click();""")
        time.sleep(3)
    if not until(d, "return !!document.querySelector('a[href*=\"/av/content/\"],a[href^=\"https://al.fanza.co.jp/\"]')"):
        raise Blocked("作品一覧を表示できません (海外からのアクセス制限の可能性)。" + where(d))
    until(d, "return !!document.querySelector('.my-best-toggle')", timeout=10)
    time.sleep(3)
    return d.find_elements(By.CSS_SELECTOR, "#my-best-filter-panel .my-best-toggle")


def dmm_display(d):
    toggles = open_dmm_list(d)
    if not toggles or not toggles[0].is_displayed():
        raise Broken("「BEST・ベスト除外」スイッチが表示されません")
    return "「BEST・ベスト除外」スイッチを表示"


def dmm_button(d):
    if not open_dmm_list(d):
        raise Broken("押すスイッチがありません")
    hidden = "return document.querySelectorAll('.my-best-hidden').length"
    state = "return document.querySelector('.my-best-toggle')?.getAttribute('aria-pressed')==='%s'"
    css = "#my-best-filter-panel .my-best-toggle"
    click(d, d.find_element(By.CSS_SELECTOR, css))
    if not until(d, state % "true", timeout=3):
        raise Broken("スイッチを押してもONになりません")
    time.sleep(1)
    count = d.execute_script(hidden)
    left = d.execute_script("""return [...document.querySelectorAll('a[data-e2eid="title"]')]
      .filter(a=>a.offsetParent&&/BEST|ＢＥＳＴ|ベスト/i.test(a.textContent)).length""")
    if left:
        raise Broken(f"ONにしてもベスト盤が{left}件表示されたままです")
    click(d, d.find_element(By.CSS_SELECTOR, css))
    if not until(d, state % "false", timeout=3) or d.execute_script(hidden):
        raise Broken("スイッチをOFFに戻しても元の表示に戻りません")
    return f"ONで{count}件を非表示、OFFで元に戻ることを確認"


def dmm_link(d):
    open_dmm_list(d)
    r = d.execute_script("""const a=[...document.querySelectorAll('a[href]')].map(x=>x.href);
      const aff=h=>{const u=new URL(h); return u.origin==='https://al.fanza.co.jp'&&u.searchParams.get('af_id')==='6dy-990'
        &&/\\/av\\/content\\/.*[?&]id=/.test(u.searchParams.get('lurl')||'');};
      return {ok:a.filter(h=>h.startsWith('https://al.fanza.co.jp/')&&aff(h)).length,
              raw:a.filter(h=>/^https:\\/\\/video\\.dmm\\.co\\.jp\\/av\\/content\\/.*[?&]id=/.test(h)).length};""")
    return links_result(r)


# 楽天・Yahoo!ショッピング

STORES = {
    # 開く商品ページ: 検索URL, 商品URLの先頭, パネルに出る相手サイト, 変換後のリンクの先頭
    "rakuten": ("https://search.rakuten.co.jp/search/mall/{jan}/", "https://item.rakuten.co.jp/", "yahoo",
                "https://ck.jp.ap.valuecommerce.com/servlet/referral?sid=3786417&pid=892739510&vc_url=https"),
    "yahoo": ("https://shopping.yahoo.co.jp/search?p={jan}", "https://store.shopping.yahoo.co.jp/", "rakuten",
              "https://hb.afl.rakuten.co.jp/hgc/5905da82.9c82628c.5905da83.9146430e/?pc=https"),
}

PANEL = """
const h=document.getElementById('ext-price-compare-panel'); if(!h||!h.shadowRoot) return null;
const p=h.shadowRoot.querySelector('.panel.'+arguments[0]); if(!p) return null;
if(p.textContent.includes('読み込み中')) return null;
return {links:[...p.querySelectorAll('a')].map(a=>a.href), prices:p.querySelectorAll('.price').length,
        error:p.querySelector('.error')?.textContent||'', note:p.querySelector('.note')?.textContent||''};
"""


def open_store_item(d, store):
    """価格が出る商品ページを開き、パネルの内容を返す。"""
    search, item_prefix, other, _ = STORES[store]
    last = None
    for jan in JANS:
        d.get(search.format(jan=jan))
        url = until(d, """return [...document.querySelectorAll('a[href]')].map(x=>x.href)
          .find(h=>h.startsWith(arguments[0])&&new URL(h).pathname.split('/').filter(Boolean).length>=2)||null;""",
                    item_prefix, timeout=10)
        if not url:
            last = last or Blocked("検索結果から商品を開けません。" + where(d))
            continue
        d.get(url)
        r = until(d, PANEL, other)
        if not r and not d.current_url.startswith(item_prefix):
            last = Blocked("商品ページを開けません。" + where(d))
        elif not r:
            last = Broken(f"価格比較パネルが表示されません ({d.current_url[:100]})")
        elif r["error"]:
            kind = Blocked if "HTTP 4" in r["error"] or "HTTP 5" in r["error"] else Broken
            last = kind(f"パネルのエラー表示: {r['error']}")
        elif not r["prices"]:
            last = Broken(f"価格が1件も表示されません: {r['note']} (JAN {jan})")
        else:
            return r, jan
    raise last


def store_display(store):
    def check(d):
        r, jan = open_store_item(d, store)
        return f"価格比較パネルに価格{r['prices']}件を表示 (JAN {jan})"
    return check


def store_button(store):
    def check(d):
        open_store_item(d, store)
        panel = d.find_element(By.ID, "ext-price-compare-panel").shadow_root.find_element(
            By.CSS_SELECTOR, ".panel." + STORES[store][2])
        button = panel.find_element(By.CSS_SELECTOR, ".header button")
        body = panel.find_element(By.CSS_SELECTOR, ".body")
        click(d, button)
        if body.is_displayed():
            raise Broken("折りたたみボタンを押しても閉じません")
        click(d, button)
        if not body.is_displayed():
            raise Broken("折りたたみボタンをもう一度押しても開きません")
        return "折りたたみボタンで閉じる・開くの両方を確認"
    return check


def store_link(store):
    def check(d):
        r, _ = open_store_item(d, store)
        bad = [u for u in r["links"] if not u.startswith(STORES[store][3])]
        if bad or not r["links"]:
            raise Broken(f"アフィリエイトリンクになっていないリンクが{len(bad)}件あります")
        return f"パネル内のリンク{len(r['links'])}件がすべてアフィリエイトリンク"
    return check


CHECKS = {
    "ext-DLsiteTitleCopy": [
        ("表示の追加", dlsite_display), ("ボタン操作", dlsite_button), ("リンクの変化", dlsite_link)],
    "ext-CensoredActress": [
        ("表示の追加", dmm_display), ("ボタン操作", dmm_button), ("リンクの変化", dmm_link)],
    "ext-YahooRakuten": [
        (f"{label}: {name}", make(store))
        for store, label in (("rakuten", "楽天の商品ページ"), ("yahoo", "Yahoo!の商品ページ"))
        for name, make in (("表示の追加", store_display), ("ボタン操作", store_button), ("リンクの変化", store_link))],
}


# ---------- 実行 ----------

def attempt(d, fn):
    try:
        return "OK", fn(d)
    except Blocked as e:
        return "BLOCKED", str(e)
    except Broken as e:
        return "NG", str(e)
    except WebDriverException as e:
        return "BLOCKED", "ブラウザ操作に失敗: " + (e.msg or type(e).__name__).splitlines()[0][:200]


def run_extension(browser, repo, path, version):
    rows = []
    row = lambda name, status, detail: rows.append(
        {"browser": browser, "extension": repo, "version": version, "check": name, "status": status, "detail": detail})
    if path is None:
        row("読み込み", "UNSUPPORTED", "manifest.json に background.scripts がなく、Firefox では background が動きません")
        return rows
    d = None
    try:
        try:
            d = start(browser)
        except Exception as e:
            log = OUT / f"{browser}-driver.log"
            if log.exists():  # 原因調査用
                print(log.read_text(encoding="utf-8", errors="replace")[-8000:])
            row("読み込み", "BLOCKED", f"ブラウザを起動できません: {str(e).splitlines()[0][:200]}")
            return rows
        try:
            install(d, browser, path)
        except Exception as e:
            row("読み込み", "NG", f"拡張機能を読み込めません: {str(e).splitlines()[0][:200]}")
            return rows
        for i, (name, fn) in enumerate(CHECKS[repo]):
            status, detail = attempt(d, fn)
            if status != "OK":  # 一時的な失敗を除くため1回だけやり直す
                time.sleep(5)
                status, detail = attempt(d, fn)
            if status != "OK":
                try:
                    d.save_screenshot(str(OUT / f"{'mock' if MOCK else 'live'}-{browser}-{i + 1}.png"))
                except WebDriverException:
                    pass
            row(name, status, detail)
    finally:
        if d:
            d.quit()
    return rows


def main():
    browser = sys.argv[1]
    name = os.environ.get("GITHUB_REPOSITORY", ROOT.name).split("/")[-1].lower()
    repo = next((k for k in CHECKS if k.lower() == name), None)
    if repo is None:
        sys.exit(f"{name} の確認内容が monitor.py の CHECKS にありません")
    OUT.mkdir(exist_ok=True)
    if MOCK:
        import mock_site
        mock_site.start(JANS[0])
    with tempfile.TemporaryDirectory() as tmp:
        rows = run_extension(browser, repo, *package(ROOT, browser, Path(tmp)))

    now = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M")
    md = [f"### {'模擬ページ' if MOCK else '実サイト'}: {repo} {rows[0]['version']} / {browser} ({now} 日本時間)", "", "| 確認項目 | 判定 | 詳細 |", "|---|---|---|"]
    md += [f"| {r['check']} | {r['status']} | {r['detail'].replace('|', '/')} |" for r in rows]
    text = "\n".join(md) + "\n"
    (OUT / f"result-{'mock' if MOCK else 'live'}.md").write_text(text, encoding="utf-8")
    print(text)
    failed = ("NG", "BLOCKED") if MOCK else ("NG",)  # 模擬ページは必ず開けるはず
    for r in rows:  # Actions の画面に注釈を出す
        if r["status"] != "OK":
            level = "error" if r["status"] in failed else "warning"
            print(f"::{level} title={browser} {r['check']} {r['status']}::{r['detail']}")
    return 1 if any(r["status"] in failed for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
