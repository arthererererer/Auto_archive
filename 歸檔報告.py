# -*- coding: utf-8 -*-
"""
每日報告區：依上市櫃股票清單將根目錄檔案歸檔至 {代號}{名稱} 資料夾，無法判定者移至「待分類」。
"""

from __future__ import annotations

import csv
import re
import shutil
import sys
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

BASE = Path(__file__).resolve().parent
CSV_PATH = BASE / "Variable_setting" / "上市櫃股票清單.csv"
PENDING_DIR = BASE / "待分類"

# 不處理的檔名（腳本與說明等）
SKIP_NAMES = frozenset(
    {
        "歸檔報告.py",
        "archive_reports.py",
        "README.md",
        "歸檔報告.bat",
    }
)

# 檔名中擷取 4 位連續數字（可能重疊多個候選代號）
DIGIT4_PATTERN = re.compile(r"\d{4}")

# 常見券商格式：晶碩(6491 TT)、智易(3596 TT)（支援全形括號）
TT_CODE_PATTERN = re.compile(r"[（(]\s*(\d{4})\s+TT\s*[）)]", re.IGNORECASE)

# 中信等：(4744,B)、（8358，I）— 逗號後為評等／字母，避免誤抓 (2025,11) 類日期
CTBC_PAREN_CODE_PATTERN = re.compile(
    r"[（(](\d{4})[,，](?=[A-Za-z_+\-（）\s\u4e00-\u9fff])"
)

# Windows 資料夾／檔名不可用字元（CSV 名稱可能含 * 等符號）
_WIN_INVALID_IN_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_windows_folder_segment(name: str) -> str:
    """
    將名稱轉成可在 Windows 建立資料夾的字串（移除非法字元與結尾空白／句點）。
    """
    s = _WIN_INVALID_IN_NAME.sub("", name)
    s = s.rstrip(" .")
    return s if s else "_"


def load_stock_list(path: Path) -> dict[str, str]:
    """讀取 CSV：代號 -> 名稱。若代號重複，以第一次出現為準。"""
    stocks: dict[str, str] = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            code = (row.get("代號") or "").strip()
            name = (row.get("名稱") or "").strip()
            if not code or not name:
                continue
            if code not in stocks:
                stocks[code] = name
    return stocks


def strip_date_noise_for_digits(s: str) -> str:
    """
    移除檔名中常被誤判為股票代號的日期片段（不含「(#### TT)」內之代號）。
    """
    out = s
    # (2025.11.28)
    out = re.sub(r"[（(]\s*\d{4}\.\d{1,2}\.\d{1,2}\s*[）)]", " ", out)
    # 檔名尾端或中間之 YYYYMMDD（8 位，合理年月日）
    out = re.sub(
        r"(?<!\d)(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d)",
        " ",
        out,
    )
    # 2026年展望、1999年
    out = re.sub(r"(?<!\d)(?:19|20)\d{2}年", " ", out)
    # 8～12 位連續數字（常為日期或錯誤輸入如 202510014），避免拆成多個 4 位代號
    out = re.sub(r"(?<!\d)\d{8,12}(?!\d)", " ", out)
    return out


def name_candidates_longest_match(stem: str, stocks: dict[str, str]) -> set[str]:
    """
    以「名稱」子字串比對時，若同時命中較短與較長公司名（例如「大立」與「大立光」、
    「大成」與「大成鋼」），只保留字數最長者，避免誤多候選。
    """
    pairs: list[tuple[str, str]] = []
    for code, name in stocks.items():
        if len(name) >= 2 and name in stem:
            pairs.append((code, name))
    if not pairs:
        return set()
    max_len = max(len(name) for _, name in pairs)
    return {code for code, name in pairs if len(name) == max_len}


def try_ctbc_paren_code(stem: str, stocks: dict[str, str]) -> str | None:
    """(####,評等) 或（####，…）。"""
    m = CTBC_PAREN_CODE_PATTERN.search(stem)
    if m:
        code = m.group(1)
        if code in stocks:
            return code
    return None


def try_leading_code_first_segment(stem: str, stocks: dict[str, str]) -> str | None:
    """行首「代號 名稱｜…」或「代號 名稱|…」（全形／半形分隔）；第一段須含 CSV 公司名。"""
    m = re.match(r"^(\d{4})\s+", stem)
    if not m:
        return None
    code = m.group(1)
    if code not in stocks:
        return None
    bar = re.search(r"[|｜]", stem)
    first = stem[: bar.start()] if bar else stem
    if stocks[code] in first:
        return code
    return None


def try_yyyymmdd_dash_code(stem: str, stocks: dict[str, str]) -> str | None:
    """20250701 - 2382 廣達 …"""
    m = re.search(
        r"(?<!\d)(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\s*-\s*(\d{4})(?=\s)",
        stem,
    )
    if m:
        code = m.group(1)
        if code in stocks:
            return code
    return None


def try_hyphen_code_hyphen(stem: str, stocks: dict[str, str]) -> str | None:
    """宏遠-3037-欣興-…（取中間代號，且下一段須與 CSV 名稱相符）。"""
    cleaned = strip_date_noise_for_digits(stem)
    m = re.search(r"[-－](\d{4})[-－]([^-－|｜]+)", cleaned)
    if not m:
        return None
    code, seg = m.group(1), m.group(2).strip()
    if code not in stocks:
        return None
    nm = stocks[code]
    if nm in seg or seg in nm:
        return code
    return None


def try_double_code_underscore(stem: str, stocks: dict[str, str]) -> str | None:
    """1540_6840東研信超…（優先符合尾段公司全名者）。"""
    m = re.match(r"^(\d{4})_(\d{4})(.+)$", stem)
    if not m:
        return None
    c1, c2, tail = m.group(1), m.group(2), m.group(3)
    for c in (c2, c1):
        if c in stocks and stocks[c] in tail:
            return c
    return None


def try_code_before_company_suffix(stem: str, stocks: dict[str, str]) -> str | None:
    """去日期雜訊後，擷取「4 位代號緊接 CSV 公司全名」（如 1795美時）；優先比對較長公司名。"""
    cleaned = strip_date_noise_for_digits(stem)
    for code, name in sorted(stocks.items(), key=lambda x: len(x[1]), reverse=True):
        if len(name) < 2:
            continue
        m = re.search(rf"(\d{{4}})({re.escape(name)})", cleaned)
        if m and m.group(1) == code:
            return code
    return None


def classify_filename(filename: str, stocks: dict[str, str]) -> str | None:
    """
    回傳唯一匹配的代號；0 個或多於 1 個候選則回傳 None（應歸待分類）。
    """
    stem = Path(filename).name

    tt_codes = TT_CODE_PATTERN.findall(stem)
    tt_valid = [c for c in tt_codes if c in stocks]
    if tt_valid:
        tt_unique = set(tt_valid)
        if len(tt_unique) > 1:
            return None
        return next(iter(tt_unique))

    r = try_ctbc_paren_code(stem, stocks)
    if r:
        return r

    r = try_leading_code_first_segment(stem, stocks)
    if r:
        return r

    r = try_yyyymmdd_dash_code(stem, stocks)
    if r:
        return r

    r = try_hyphen_code_hyphen(stem, stocks)
    if r:
        return r

    r = try_double_code_underscore(stem, stocks)
    if r:
        return r

    r = try_code_before_company_suffix(stem, stocks)
    if r:
        return r

    digit_candidates: set[str] = set()
    cleaned = strip_date_noise_for_digits(stem)
    for chunk in DIGIT4_PATTERN.findall(cleaned):
        if chunk in stocks:
            digit_candidates.add(chunk)

    name_candidates = name_candidates_longest_match(stem, stocks)

    all_candidates = digit_candidates | name_candidates
    if len(all_candidates) == 1:
        return next(iter(all_candidates))
    return None


def stock_folder_name(code: str, stocks: dict[str, str]) -> str:
    safe = sanitize_windows_folder_segment(stocks[code])
    return f"{code}{safe}"


def unique_path(dest: Path) -> Path:
    """若 dest 已存在，產生 檔名_1.ext、檔名_2.ext …"""
    if not dest.exists():
        return dest
    parent = dest.parent
    stem = dest.stem
    suffix = dest.suffix
    n = 1
    while True:
        candidate = parent / f"{stem}_{n}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1


def collect_root_files(base: Path) -> list[Path]:
    out: list[Path] = []
    for p in base.iterdir():
        if not p.is_file():
            continue
        if p.name in SKIP_NAMES:
            continue
        out.append(p)
    out.sort(key=lambda x: (x.name.lower(), str(x)))
    return out


def main() -> int:
    if not CSV_PATH.is_file():
        print(f"找不到股票清單：{CSV_PATH}", file=sys.stderr)
        return 1

    stocks = load_stock_list(CSV_PATH)
    if not stocks:
        print("股票清單為空或無法解析。", file=sys.stderr)
        return 1

    PENDING_DIR.mkdir(parents=True, exist_ok=True)

    root_files = collect_root_files(BASE)
    if not root_files:
        print("「每日報告區」根目錄沒有需要處理的檔案。")
        print(
            "摘要：已歸檔至個股資料夾 0 個、"
            "已歸檔至「待分類」0 個、略過 0 個。"
        )
        return 0

    # (來源路徑, 目標檔案路徑, 是否為待分類)
    planned: list[tuple[Path, Path, bool]] = []
    for src in root_files:
        code = classify_filename(src.name, stocks)
        if code is None:
            dest_dir = PENDING_DIR
            is_pending = True
        else:
            dest_dir = BASE / stock_folder_name(code, stocks)
            is_pending = False
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_file = dest_dir / src.name
        planned.append((src, dest_file, is_pending))

    # 同名衝突：目標資料夾內已存在相同檔名（且非本次來源檔）
    conflicts: list[tuple[Path, Path]] = []
    for src, dest_file, _ in planned:
        if dest_file.is_file() and dest_file.resolve() != src.resolve():
            conflicts.append((src, dest_file))

    conflicts.sort(key=lambda x: (x[0].name.lower(), str(x[1])))

    if conflicts:
        print("以下檔案搬入時會與「目標資料夾內既有檔案」同名，請逐筆選擇處理方式：\n")
        for i, (src, dest_file) in enumerate(conflicts, 1):
            print(f"  [{i}] 來源：{src.name}")
            print(f"      目標：{dest_file}")
        print()

    resolutions: dict[Path, str] = {}
    for src, dest_file in conflicts:
        while True:
            print(f"檔案：{src.name}")
            print(f"目標已存在：{dest_file}")
            print("  1 = 略過（不搬移此檔）")
            print("  2 = 覆蓋（以來源檔取代目標檔）")
            print("  3 = 改名後搬入（自動產生不衝突的檔名）")
            choice = input("請輸入 1 / 2 / 3：").strip()
            if choice in ("1", "2", "3"):
                resolutions[src] = {"1": "skip", "2": "overwrite", "3": "rename"}[choice]
                print()
                break
            print("無效輸入，請重新輸入 1、2 或 3。\n")

    moved_stock = 0
    moved_pending = 0
    skipped = 0

    for src, dest_file, is_pending in planned:
        if src in resolutions:
            act = resolutions[src]
            if act == "skip":
                skipped += 1
                continue
            if act == "overwrite":
                if dest_file.is_file():
                    dest_file.unlink()
                try:
                    shutil.move(str(src), str(dest_file))
                except OSError as e:
                    print(f"搬移失敗：{src} -> {dest_file}\n原因：{e}", file=sys.stderr)
                    skipped += 1
                    continue
                if is_pending:
                    moved_pending += 1
                else:
                    moved_stock += 1
                continue
            if act == "rename":
                final_dest = unique_path(dest_file)
                try:
                    shutil.move(str(src), str(final_dest))
                except OSError as e:
                    print(f"搬移失敗：{src} -> {final_dest}\n原因：{e}", file=sys.stderr)
                    skipped += 1
                    continue
                if is_pending:
                    moved_pending += 1
                else:
                    moved_stock += 1
                continue

        # 無預先衝突紀錄：可能無衝突，或不在 conflicts 清單（理論上不會）
        if dest_file.is_file() and dest_file.resolve() != src.resolve():
            # 防呆：應已在 conflicts；若未處理則略過
            skipped += 1
            continue

        if src.resolve() == dest_file.resolve():
            continue

        try:
            shutil.move(str(src), str(dest_file))
        except OSError as e:
            print(f"搬移失敗：{src} -> {dest_file}\n原因：{e}", file=sys.stderr)
            skipped += 1
            continue
        if is_pending:
            moved_pending += 1
        else:
            moved_stock += 1

    print("—" * 40)
    print(
        f"摘要：已歸檔至個股資料夾 {moved_stock} 個、"
        f"已歸檔至「待分類」{moved_pending} 個、略過 {skipped} 個。"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已中斷執行。", file=sys.stderr)
        sys.exit(130)
