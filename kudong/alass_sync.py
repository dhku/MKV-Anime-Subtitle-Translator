"""alass를 Python에서 쓰기 위한 래퍼.

    from alass_sync import sync

    result = sync("reference.ass", "target.ass", "output.ass")
    for seg in result.segments:
        print(seg)

동작 방식
1. alass-cli(또는 alass)를 subprocess로 실행해 output에 바로 저장한다.
   (alass는 시간만 바꾸고 헤더, 스타일, 태그, BOM, 줄바꿈은 원본 그대로 둔다.)
   skip_interjections=True면 짧은 감탄사·숨소리 줄을 뺀 대사만 alass에 넣고,
   결과 오프셋을 전체 줄에 적용해 시간만 바꿔 저장한다.
2. 원본과 결과의 시간을 비교해 구간(segment)별 오프셋과
   0초 아래로 밀려 시작이 0초로 고정된 줄 수를 알려준다.

맞출 자막(target)과 output은 같은 형식이어야 한다 (.ass → .ass, .srt → .srt).
alass는 형식 변환을 하지 않는다. 기준 자막(reference)은 형식이 달라도 된다.
"""
from __future__ import annotations

import bisect
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


# ---------------------------------------------------------------- 시간 읽기
_SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def _ass_t(t: str) -> float:
    h, m, s = t.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _times(path: str | os.PathLike) -> list[tuple[float, float]]:
    """자막 파일의 (시작, 끝) 목록. ASS/SSA는 Dialogue 줄, 그 외는 SRT로 읽는다."""
    text = Path(path).read_bytes().decode("utf-8-sig", errors="replace")
    if Path(path).suffix.lower() in (".ass", ".ssa"):
        out = []
        for ln in text.splitlines():
            if ln.startswith("Dialogue:"):
                p = ln.split(",", 9)
                out.append((_ass_t(p[1]), _ass_t(p[2])))
        return out
    out = []
    for g in _SRT_TIME.findall(text):
        a = list(map(int, g))
        ms = lambda h, m, s, f, n: h * 3600 + m * 60 + s + f / (10 ** n)
        out.append((ms(*a[0:4], len(g[3])), ms(*a[4:8], len(g[7]))))
    return out


# ---------------------------------------------------------------- 기준 자막 정리
# 표지(화면 글자)·크레딧 줄은 음성과 무관하므로 싱크 기준에서 뺀다.
# 스타일 이름은 부분 일치(sign_generic, Signs, OP Credits 등),
# 화자(Name) 칸은 사람 이름과 겹치지 않도록 단어 단위로 비교한다(text, credits, sign 등).
_SIGN_STYLE = re.compile(
    r"sign|credit|staff|title|screen|caption|card|telop|note|place|location"
    r"|テロップ|看板|タイトル|クレジット|スタッフ", re.I)
_SIGN_NAME = re.compile(
    r"(?<![a-z])(?:signs?|credits?|staff|text|titles?|screen|captions?|cards?|telop|notes?|tl ?notes?)(?![a-z])"
    r"|テロップ|看板|タイトル|クレジット|スタッフ", re.I)
_ASS_DRAWING = re.compile(r"\\p[1-9]")
_ASS_TAGS = re.compile(r"\{[^{}]*\}")
_ASS_DEFAULT_FIELDS = ["layer", "start", "end", "style", "name",
                       "marginl", "marginr", "marginv", "effect", "text"]


# 화자 칸의 "Sign Overlap"은 표지와 시간이 겹치는 대사라는 뜻이므로 대사로 본다. (SubsPlease)
# 예외 단어는 overlap 하나로 한정한다. speech·dialogue까지 넣으면 "text (speech bubble)" 같은
# 말풍선 표지가 대사로 살아난다.
_OVERLAP_NAME = re.compile(r"overlap", re.I)


def is_sign_line(style: str, name: str, text: str) -> bool:
    """ASS Dialogue 한 줄이 표지·크레딧(화면 글자)인지 판별한다."""
    # 그림 태그와 표지 스타일(sign_* 등)은 화자 칸과 상관없이 항상 표지
    if _ASS_DRAWING.search(text or "") or _SIGN_STYLE.search(style or ""):
        return True
    if _OVERLAP_NAME.search(name or ""):
        return False
    return bool(_SIGN_NAME.search(name or ""))


def _srt_t(x: float) -> str:
    ms = int(round(max(0.0, x) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ass_dialogues(text: str):
    """ASS/SSA 본문에서 (시작, 끝, 대사, 표지·크레딧 여부)를 차례로 낸다. 대사는 태그를 뺀 글자."""
    section, fields = "", None
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            continue
        if section != "events":
            continue
        if s.lower().startswith("format:"):
            fields = [f.strip().lower() for f in s[7:].split(",")]
            continue
        m = re.match(r"dialogue\s*:\s?(.*)$", s, re.I)
        if not m:
            continue
        names = fields if fields and "text" in fields else _ASS_DEFAULT_FIELDS
        values = m.group(1).split(",", len(names) - 1)
        if len(values) < len(names):
            continue
        row = dict(zip(names, values))
        body = row.get("text", "")
        plain = _ASS_TAGS.sub("", body).replace("\\N", " ").replace("\\n", " ").replace("\\h", " ").strip()
        try:
            start, end = _ass_t(row["start"]), _ass_t(row["end"])
        except (KeyError, ValueError):
            continue
        sign = is_sign_line(row.get("style", "").strip(), row.get("name", "").strip(), body)
        yield start, end, plain, sign


def _srt_dialogues(text: str):
    """SRT 본문에서 (시작, 끝, 대사, False)를 차례로 낸다. SRT에는 표지·크레딧 구분이 없다."""
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.strip().splitlines()
        for i, ln in enumerate(lines):
            m = _SRT_TIME.search(ln)
            if not m:
                continue
            g = m.groups()
            a = list(map(int, g))
            t = lambda h, mi, s_, f, n: h * 3600 + mi * 60 + s_ + f / (10 ** n)
            plain = " ".join(x.strip() for x in lines[i + 1:] if x.strip())
            yield t(*a[0:4], len(g[3])), t(*a[4:8], len(g[7])), re.sub(r"<[^>]+>", "", plain).strip(), False
            break


def speech_reference(src: str | os.PathLike, out: str | os.PathLike, *,
                     until: float | None = None) -> tuple[Path, int, int, int]:
    """기준 자막에서 싱크 기준으로 쓸 대사만 SRT로 out에 저장한다.

    - ASS/SSA는 표지·크레딧 줄과 빈 줄을 뺀다. SRT(Whisper, 텍스트 내장 자막)는 빈 줄만 뺀다.
    - until이 있으면 시작 시간이 until보다 큰 줄을 뺀다. 맞출 자막에는 없고 기준 자막에만 있는
      끝부분(다음화 예고 등)에 alass가 끌려가지 않게 하려는 것이다. None이면 자르지 않는다.

    반환 (out 경로, 남긴 줄 수, 표지·크레딧 등으로 뺀 줄 수, 끝부분에서 뺀 줄 수).
    남는 대사가 없으면 ValueError.
    """
    text = Path(src).read_bytes().decode("utf-8-sig", errors="replace")
    rows = (_ass_dialogues(text) if Path(src).suffix.lower() in (".ass", ".ssa")
            else _srt_dialogues(text))
    blocks, removed, tail = [], 0, 0
    for start, end, plain, sign in rows:
        if sign or not plain:
            removed += 1
        elif until is not None and start > until:
            tail += 1
        else:
            blocks.append((start, end, plain))
    if not blocks:
        raise ValueError(f"{src}에서 싱크 기준으로 쓸 대사가 없습니다.")
    blocks.sort(key=lambda b: (b[0], b[1]))
    out = Path(out)
    out.write_text("\n\n".join(f"{i}\n{_srt_t(a)} --> {_srt_t(b)}\n{t}"
                               for i, (a, b, t) in enumerate(blocks, 1)) + "\n", encoding="utf-8")
    return out, len(blocks), removed, tail


# ---------------------------------------------------------------- 감탄사 판별
# 맞출 자막(일본어)의 짧은 감탄사·숨소리(はっ…, ハーッ…, ぐっ… ぐっ…)는 레퍼런스(영어)에 대응하는
# 줄이 거의 없다. 이런 줄이 촘촘하면 alass가 틀린 오프셋에서도 우연히 겹치는 점수를 얻어
# 구간을 제대로 나누지 못한다. (예: 방송판 아방만 오프셋이 5초 다른데 전체를 한 구간으로 맞춤)
_SMALL_KANA = re.compile(r"[っッぁぃぅぇぉゃゅょゎァィゥェォャュョヮーｰ]")
_KANA_WORD = re.compile(r"[ぁ-ゖァ-ヺー]+")
_WORD = re.compile(r"[^\W_]+")
# 같은 글자 반복을 감탄사로 보는 글자 (ハハッ, ふふ, うう). ここ·ええ 같은 낱말은 대사로 둔다.
_REPEAT_KANA = set("はハふフへヘほホひヒあアうウ")


def is_interjection(text: str) -> bool:
    """대사가 짧은 감탄사·숨소리이거나 글자 없이 기호뿐(📱, ♬～)이면 True.

    낱말마다 작은 가나·장음을 빼고 한 글자(はっ, ハーッ, ニャー)이거나
    웃음·숨소리 글자의 반복(ハハッ)이면 감탄사로 본다. 한자·숫자·로마자가 있으면 대사.
    """
    words = _WORD.findall(_ASS_TAGS.sub("", text).replace("\\N", " ").replace("\\n", " "))
    if not words:
        return True
    for w in words:
        if not _KANA_WORD.fullmatch(w):
            return False
        core = _SMALL_KANA.sub("", w)
        if len(core) <= 1 or (len(set(core)) == 1 and core[0] in _REPEAT_KANA):
            continue
        return False
    return True


def _texts(path: Path) -> list[str] | None:
    """_times와 같은 순서·개수의 대사 목록. 개수를 맞출 수 없으면 None."""
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    if path.suffix.lower() in (".ass", ".ssa"):
        return [(ln.split(",", 9) + [""] * 10)[9] for ln in text.splitlines() if ln.startswith("Dialogue:")]
    rows = [plain for _, _, plain, _ in _srt_dialogues(text)]
    return rows if len(rows) == len(_times(path)) else None


def _write_times(src: Path, out: Path, times: list[tuple[float, float]]) -> None:
    """src의 시간만 times로 바꿔 out에 쓴다. 바이트 단위로 고쳐 인코딩·BOM·줄바꿈·태그는 그대로 둔다."""
    data = src.read_bytes()
    it = iter(times)
    if src.suffix.lower() in (".ass", ".ssa"):
        lines = data.splitlines(keepends=True)
        for i, ln in enumerate(lines):
            if ln.startswith(b"Dialogue:"):
                p = ln.split(b",", 3)
                a, b = next(it)
                p[1], p[2] = _fmt(a).encode(), _fmt(b).encode()
                lines[i] = b",".join(p)
        out.write_bytes(b"".join(lines))
        return
    pattern = re.compile(_SRT_TIME.pattern.encode())

    def repl(_m):
        a, b = next(it)
        return f"{_srt_t(a)} --> {_srt_t(b)}".encode()
    out.write_bytes(pattern.sub(repl, data))


def _spread(orig, anchors, anchor_new):
    """앵커 줄의 결과 오프셋을 전체 줄에 적용한 새 시간 목록과 0초 고정 줄 수.

    앵커 줄은 alass 결과를 그대로 쓰고, 나머지 줄은 시작 시간이 가장 가까운 앵커의 오프셋만큼 옮긴다.
    0초 아래로 밀리면 alass처럼 길이를 유지한 채 0초에서 시작하게 한다.
    """
    deltas = {i: ns - orig[i][0] for i, (ns, _) in zip(anchors, anchor_new)}
    keys = sorted((orig[i][0], i) for i in anchors)
    starts = [k[0] for k in keys]
    new, clamped = [], 0
    for i, (a, b) in enumerate(orig):
        if i in deltas:
            d = deltas[i]
        else:
            j = bisect.bisect_left(starts, a)
            near = [k for k in (j - 1, j) if 0 <= k < len(keys)]
            d = deltas[keys[min(near, key=lambda k: abs(starts[k] - a))][1]]
        na, nb = a + d, b + d
        if na < 0:
            na, nb = 0.0, max(0.0, b - a)
            clamped += 1 if a > 0 else 0
        new.append((na, nb))
    return new, clamped


def last_end(path: str | os.PathLike) -> float | None:
    """자막 파일에서 가장 늦게 끝나는 줄의 끝 시간(초). 줄이 없으면 None."""
    times = _times(path)
    return max(e for _, e in times) if times else None


def _fmt(x: float) -> str:
    cs = int(round(max(0.0, x) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


# ---------------------------------------------------------------- 결과 타입
@dataclass
class Segment:
    start: float        # 원본 기준, 이 구간 첫 줄의 시작 시간(초)
    end: float          # 원본 기준, 이 구간 마지막 줄의 시작 시간(초)
    lines: int
    offset: float       # 초 단위, 음수면 당겨짐

    def __str__(self) -> str:
        return f"{_fmt(self.start)} ~ {_fmt(self.end)}  {self.lines:4d}줄  {self.offset:+.2f}s"


@dataclass
class SyncResult:
    output: Path
    segments: list[Segment] = field(default_factory=list)
    clamped: int = 0            # 0초 아래로 밀려 시작이 0초로 고정된 줄 수 (표시 시간은 유지되지만 위치가 틀림)
    log: str = ""
    suspicious: list[Segment] = field(default_factory=list)   # 구간 점프 검사에 걸린 구간 (경고만, 고치지 않음)
    skipped: int = 0            # 감탄사라 alass에 넣지 않고 가까운 대사의 오프셋을 따른 줄 수


# ---------------------------------------------------------------- alass 실행
def find_alass(explicit: str | None = None) -> str:
    """alass 실행 파일 경로를 찾는다. 못 찾으면 FileNotFoundError."""
    candidates = [explicit, os.environ.get("ALASS_PATH"),
                  "alass-cli", "alass", "alass-cli.exe", "alass.exe"]
    for c in candidates:
        if not c:
            continue
        if Path(c).is_file():
            return str(Path(c))
        found = shutil.which(c)
        if found:
            return found
    raise FileNotFoundError(
        "alass 실행 파일을 찾을 수 없습니다. PATH에 추가하거나 "
        "alass_path 인자 또는 ALASS_PATH 환경 변수로 경로를 지정하세요.")


def _segments(orig, new, tol: float = 0.015) -> list[Segment]:
    segs: list[Segment] = []
    for (os_, _), (ns, ne) in zip(orig, new):
        if ns == 0.0 and os_ > 0:     # 0초로 밀린 줄은 오프셋이 틀어져 보이므로 구간 계산에서 제외
            continue
        d = round(ns - os_, 3)
        if segs and abs(segs[-1].offset - d) < tol:
            segs[-1].end = os_
            segs[-1].lines += 1
        else:
            segs.append(Segment(os_, os_, 1, d))
    return segs


def check_segments(segments: list[Segment], *, max_lines: int = 10,
                   max_jump: float = 30.0) -> list[int]:
    """구간 점프 검사. 의심 구간의 segments 인덱스 목록을 반환한다.

    줄 수가 max_lines 이하이고 이웃 구간과의 오프셋 차이가 max_jump초보다 크면 의심한다.
    가운데 구간은 양쪽 이웃 모두와 차이가 클 때만, 맨 앞·맨 뒤 구간은 이웃 하나와만 비교한다.
    구간이 하나뿐이면 검사하지 않는다.
    (예: 한쪽 자막에만 있는 예고 대사에 끌려가 몇 줄만 100초 넘게 밀린 구간)
    """
    bad = []
    for i, seg in enumerate(segments):
        if seg.lines > max_lines:
            continue
        near = segments[max(0, i - 1):i] + segments[i + 1:i + 2]
        if near and all(abs(seg.offset - n.offset) > max_jump for n in near):
            bad.append(i)
    return bad


def sync(reference: str | os.PathLike,
         target: str | os.PathLike,
         output: str | os.PathLike,
         *,
         split: bool = True,
         split_penalty: float | None = None,
         fix_framerate: bool = False,
         exact: bool = True,
         alass_path: str | None = None,
         timeout: float = 300,
         check: bool = True,
         max_lines: int = 10,
         max_jump: float = 30.0,
         skip_interjections: bool = False) -> SyncResult:
    """target 자막을 reference(자막 또는 영상)에 맞춰 output에 저장한다.

    split          False면 전체에 오프셋 하나만 적용 (alass -l)
    split_penalty  분할 패널티 (기본 7, 클수록 덜 쪼갬)
    fix_framerate  True면 프레임레이트 추정/보정 허용 (기본은 끔, alass -g)
    exact          True면 속도 최적화를 끈다 (alass -O 0). 기본 켜짐.
                   alass 기본값(-O 1)은 근사 계산이라 시간 정밀도가 조금만 달라도
                   (예: ASS 센티초 vs SRT 밀리초) 결과가 0.1초 정도 달라질 수 있다.
    check          True면 구간 점프 검사(check_segments) 결과를 result.suspicious에 담는다.
                   결과 파일은 고치지 않는다.
    skip_interjections  True면 짧은 감탄사·숨소리·기호뿐인 줄(is_interjection)을 빼고 alass를 돌린 뒤,
                   뺀 줄은 시작 시간이 가장 가까운 대사의 오프셋만큼 옮긴다.
                   남는 대사가 10줄 미만이거나 전체의 절반 미만이면 모든 줄로 돌린다.
    """
    exe = find_alass(alass_path)
    target, output = Path(target), Path(output)
    if target.suffix.lower() != output.suffix.lower():
        raise ValueError(f"target({target.suffix})과 output({output.suffix})의 형식이 같아야 합니다. "
                         "alass는 형식 변환을 하지 않습니다.")

    orig = _times(target)
    if not orig:
        raise ValueError(f"{target}에서 자막 줄을 찾지 못했습니다.")

    cmd = [exe]
    if not fix_framerate:
        cmd.append("-g")
    if not split:
        cmd.append("-l")
    if exact:
        cmd += ["-O", "0"]
    if split_penalty is not None:
        cmd += ["-p", str(split_penalty)]

    def run(tgt: Path, out: Path) -> str:
        proc = subprocess.run(cmd + [str(reference), str(tgt), str(out)], capture_output=True, timeout=timeout)
        log = (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
        if proc.returncode != 0 or not out.exists():
            err = next((ln for ln in log.splitlines() if ln.startswith("error")), log[-2000:])
            raise RuntimeError(f"alass 실행 실패 (code {proc.returncode}): {err}")
        return log

    anchors = None
    if skip_interjections:
        texts = _texts(target)
        if texts is not None:
            keep = [i for i, t in enumerate(texts) if not is_interjection(t)]
            if len(keep) < len(orig) and len(keep) >= max(10, len(orig) / 2):
                anchors = keep

    if anchors is None:
        log = run(target, output)
        new = _times(output)
        if len(new) != len(orig):
            raise RuntimeError(f"줄 수가 다릅니다: 원본 {len(orig)}, 결과 {len(new)}")
        clamped = sum(1 for (os_, _), (ns, _) in zip(orig, new) if ns == 0.0 and os_ > 0)
        skipped = 0
    else:
        # 앵커(감탄사가 아닌 대사)만 SRT로 만들어 alass에 넣고, 결과 오프셋을 전체 줄에 적용한다.
        a_in = output.with_name(output.stem + ".anchors.srt")
        a_out = output.with_name(output.stem + ".anchors.synced.srt")
        try:
            a_in.write_text("\n\n".join(
                f"{n}\n{_srt_t(orig[i][0])} --> {_srt_t(orig[i][1])}\n{_ASS_TAGS.sub('', texts[i]).strip() or '-'}"
                for n, i in enumerate(anchors, 1)) + "\n", encoding="utf-8")
            log = run(a_in, a_out)
            anchor_new = _times(a_out)
        finally:
            a_in.unlink(missing_ok=True)
            a_out.unlink(missing_ok=True)
        if len(anchor_new) != len(anchors):
            raise RuntimeError(f"줄 수가 다릅니다: 원본 {len(anchors)}, 결과 {len(anchor_new)}")
        new, clamped = _spread(orig, anchors, anchor_new)
        _write_times(target, output, new)
        new = _times(output)
        skipped = len(orig) - len(anchors)

    segments = _segments(orig, new)
    suspicious = ([segments[i] for i in check_segments(segments, max_lines=max_lines, max_jump=max_jump)]
                  if check else [])
    return SyncResult(output=output, segments=segments, clamped=clamped, log=log,
                      suspicious=suspicious, skipped=skipped)


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="alass로 자막 싱크 맞추기")
    ap.add_argument("reference", help="기준 자막 또는 영상")
    ap.add_argument("target", help="맞출 자막 (.ass / .srt)")
    ap.add_argument("output", help="저장할 파일 (target과 같은 형식)")
    ap.add_argument("--no-split", action="store_true", help="오프셋 하나만 적용")
    ap.add_argument("-p", "--split-penalty", type=float)
    ap.add_argument("--fix-framerate", action="store_true")
    ap.add_argument("--fast", action="store_true",
                    help="alass 속도 최적화 사용 (-O 1, 근사 계산)")
    ap.add_argument("--alass", help="alass 실행 파일 경로")
    ap.add_argument("--skip-interjections", action="store_true",
                    help="짧은 감탄사·기호뿐인 줄은 alass에 넣지 않고 가까운 대사의 오프셋을 적용")
    a = ap.parse_args()

    r = sync(a.reference, a.target, a.output, split=not a.no_split,
             split_penalty=a.split_penalty, fix_framerate=a.fix_framerate,
             exact=not a.fast, alass_path=a.alass, skip_interjections=a.skip_interjections)
    for s in r.segments:
        print(s)
    for s in r.suspicious:
        print(f"주의: 의심 구간 {s}")
    if r.clamped:
        print(f"주의: {r.clamped}줄이 0초 아래로 밀려 시작이 0초로 고정됐습니다.")
    print("저장:", r.output)
