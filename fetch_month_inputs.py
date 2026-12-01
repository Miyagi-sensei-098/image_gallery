"""月次更新の材料を、チャットワークの投稿リンク1本から取りそろえる。

使い方（D:\\dev\\99_sample一覧 で）:
  D:\\dev\\puzzle-gallery-venv\\Scripts\\python.exe -B fetch_month_inputs.py "<チャットワークの投稿URL>"
  オプション: --folder 26_11月データ（フォルダ名を上書き） / --no-sheet（スプシを取らない） / --no-images

やること
  1. チャットワークAPIで投稿を読み、2つのDriveリンクを拾う
     - 見出しに「jpg」を含むもの → ギャラリー用jpgフォルダ
     - 見出しに「保管」を含むもの → 「○月データ_保管」フォルダ（index.js の googleDriveFolderId）
  2. jpgフォルダ（リンクを知っている人に共有）の中身を {YY}_{MM}月データ/ に落とす
  3. 品番スプシ（URL固定）を xlsx で 00_list_xlsx/ に書き出す（同名ファイルを上書き）
  4. 結果を _month_inputs.json に書く（保管フォルダIDなど。git には入れない）

鍵：環境変数 CHATWORK_API_TOKEN（画面には出さない）。Driveとスプシは「リンクを知っている人」共有なのでログイン不要。
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
SHEET_ID = "1lynmdgLvQMA1jQx4_ST230EXzlxpmxa2zMnliS7xtv4"   # ★★チームまさ★★楽天制作関連_共有_2026年度4月-3月
SHEET_FILE = "★★チームまさ★★楽天制作関連_共有_2026年度4月-3月.xlsx"
CW_API = "https://api.chatwork.com/v2"
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")


def cw_token() -> str:
    t = os.environ.get("CHATWORK_API_TOKEN")
    if not t and sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            t = winreg.QueryValueEx(k, "CHATWORK_API_TOKEN")[0]
    if not t:
        raise SystemExit("CHATWORK_API_TOKEN が見つかりません")
    return t


def read_message(url: str) -> tuple[str, int]:
    m = re.search(r"rid(\d+)-(\d+)", url)
    if not m:
        raise SystemExit("チャットワークの投稿URL（…#!rid数字-数字）ではありません")
    rid, mid = m.groups()
    r = requests.get(f"{CW_API}/rooms/{rid}/messages/{mid}",
                     headers={"X-ChatWorkToken": cw_token()}, timeout=30)
    if r.status_code >= 400:
        raise SystemExit(f"投稿を読めませんでした（{r.status_code}）")
    j = r.json()
    return j["body"], j["send_time"]


def find_links(body: str) -> dict[str, dict]:
    """【見出し】の次の行にある Drive フォルダURL を見出しごとに拾う。"""
    out = {}
    label = ""
    for line in body.splitlines():
        line = line.strip()
        lm = re.match(r"【(.+?)】", line)
        if lm:
            label = lm.group(1)
            continue
        fm = re.search(r"drive\.google\.com/drive/folders/([A-Za-z0-9_-]+)", line)
        if fm and label:
            if "jpg" in label.lower():
                out["jpg"] = {"label": label, "id": fm.group(1)}
            elif "保管" in label:
                out["hokan"] = {"label": label, "id": fm.group(1)}
            label = ""
    return out


def month_folder_name(*labels: str) -> str:
    for lb in labels:
        m = re.search(r"(20\d{2})年(\d{1,2})月", lb)
        if m:
            return f"{m.group(1)[2:]}_{int(m.group(2)):02d}月データ"
    raise SystemExit("見出しから年月が読めません。--folder で指定してください")


def list_folder(folder_id: str) -> list[tuple[str, str]]:
    r = requests.get("https://drive.google.com/embeddedfolderview",
                     params={"id": folder_id}, timeout=60)
    r.raise_for_status()
    items = re.findall(r'id="entry-([A-Za-z0-9_-]+)".*?flip-entry-title">([^<]*)<', r.text, re.S)
    return [(fid, html.unescape(name).strip()) for fid, name in items]


def download(fid: str, dest: Path) -> tuple[str, int]:
    if dest.exists() and dest.stat().st_size > 0:
        return "skip", dest.stat().st_size
    r = requests.get("https://drive.usercontent.google.com/download",
                     params={"id": fid, "export": "download"}, timeout=120)
    r.raise_for_status()
    data = r.content
    if not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[8:12] == b"WEBP"):
        raise RuntimeError(f"画像ではないデータが返りました: {dest.name}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return "ok", len(data)


def export_sheet() -> Path:
    dest = ROOT / "00_list_xlsx" / SHEET_FILE
    r = requests.get(f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export",
                     params={"format": "xlsx"}, timeout=300)
    r.raise_for_status()
    if r.content[:2] != b"PK":
        raise SystemExit("スプシの書き出しに失敗しました（共有設定が変わった可能性）")
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(r.content)
    tmp.replace(dest)
    return dest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="月次更新の材料をチャットワークの投稿から取りそろえる")
    ap.add_argument("url", help="チャットワークの投稿URL")
    ap.add_argument("--folder", help="保存先フォルダ名（例: 26_11月データ）")
    ap.add_argument("--no-sheet", action="store_true")
    ap.add_argument("--no-images", action="store_true")
    a = ap.parse_args(argv)

    body, _ = read_message(a.url)
    links = find_links(body)
    print("見つけたリンク:")
    for k in ("jpg", "hokan"):
        print(f"  {k}: {links[k]['label']} → {links[k]['id']}" if k in links else f"  {k}: 見つかりません")
    if "jpg" not in links and not a.no_images:
        raise SystemExit("jpgフォルダのリンクが投稿にありません")

    folder = a.folder or month_folder_name(*(v["label"] for v in links.values()))
    result = {"folder": folder, "links": links}

    if not a.no_images:
        entries = list_folder(links["jpg"]["id"])
        imgs = [(fid, n) for fid, n in entries if n.lower().endswith(IMAGE_EXT)]
        others = [n for _, n in entries if not n.lower().endswith(IMAGE_EXT)]
        if others:
            print(f"  画像以外（取らない）: {others}")
        dest_dir = ROOT / folder
        dest_dir.mkdir(exist_ok=True)
        print(f"{folder}/ に {len(imgs)} 枚を取得中...")
        with ThreadPoolExecutor(8) as ex:
            res = list(ex.map(lambda e: download(e[0], dest_dir / e[1]), imgs))
        got = sum(1 for s, _ in res if s == "ok")
        total = sum(n for _, n in res)
        print(f"  取得 {got} 枚 / 既存 {len(res) - got} 枚 / 合計 {total / 1e6:.1f} MB")
        result["images"] = {"count": len(imgs), "bytes": total}

    if not a.no_sheet:
        p = export_sheet()
        print(f"品番スプシ → {p.relative_to(ROOT)}（{p.stat().st_size / 1e6:.1f} MB）")

    (ROOT / "_month_inputs.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                              encoding="utf-8", newline="\n")
    if "hokan" in links:
        print(f"googleDriveFolderId（{folder}）: {links['hokan']['id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
