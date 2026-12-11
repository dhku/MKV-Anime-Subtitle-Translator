import html
import re
import unicodedata

# ASS/SRT 원문을 번역 단위로 정리하고, 번역문을 출력 규칙에 맞춰 다시 만듭니다.
ASS_HEADER = """[Script Info]
ScriptType: v4.00+
Collisions: Normal
PlayDepth: 0
PlayResX: 640
PlayResY: 360
Title: Korean
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,2,20,20,30,1
Style: TopLeft,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,7,20,20,30,1
Style: TopCenter,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,8,20,20,30,1
Style: TopRight,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,9,20,20,30,1
Style: CenterLeft,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,4,20,20,30,1
Style: CenterCenter,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,5,20,20,30,1
Style: CenterRight,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,6,20,20,30,1
Style: BottomLeft,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,1,20,20,30,1
Style: BottomCenter,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,2,20,20,30,1
Style: BottomRight,맑은 고딕,26,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,3,20,20,30,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

MAX_LINE = 20
# AI 가 번역문에 넣은 줄바꿈(\n) 위치를 렌더링 전까지 들고 다니는 표시입니다.
BREAK = ""
# AI 가 고른 줄바꿈 위치에 주는 가산점입니다. 두 줄 길이 차이가 이보다 크게 벌어지면 코드가 고른 위치를 씁니다.
_MODEL_BREAK_BONUS = 8

KIND_DIALOGUE = "대사"
KIND_INNER = "속마음"
KIND_VOICE = "음성"
KIND_ITALIC = "이탤릭"
KIND_SCREEN = "화면"
KIND_LYRICS = "가사"

# 원문의 《》, ＜＞, 이탤릭 태그를 NFKC 정규화에 영향받지 않는 사용자 영역 문자로 바꿔 추적합니다.
_INNER_OPEN, _INNER_CLOSE = "\ue001", "\ue002"
_VOICE_OPEN, _VOICE_CLOSE = "\ue003", "\ue004"
_ITALIC_OPEN, _ITALIC_CLOSE = "\ue005", "\ue006"
_MARKS = _INNER_OPEN + _INNER_CLOSE + _VOICE_OPEN + _VOICE_CLOSE + _ITALIC_OPEN + _ITALIC_CLOSE
_MARK_ACTIONS = {
    _INNER_OPEN: ("inner", True),
    _INNER_CLOSE: ("inner", False),
    _VOICE_OPEN: ("voice", True),
    _VOICE_CLOSE: ("voice", False),
    _ITALIC_OPEN: ("italic", True),
    _ITALIC_CLOSE: ("italic", False),
}
_SOURCE_MARKS = {
    "《": _INNER_OPEN,
    "》": _INNER_CLOSE,
    "≪": _INNER_OPEN,
    "≫": _INNER_CLOSE,
    "＜": _VOICE_OPEN,
    "＞": _VOICE_CLOSE,
}

_DEFAULT_ASS_FIELDS = ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"]
_JP = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uff66-\uff9d]")
_KANA = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9d]")
_LYRICS = re.compile(r"[♪♬♫♩\U0001F3B5\U0001F3B6]")
_ARROWS = re.compile(r"[➡➨➔➜➝➞➙➛→⇒⇨]")
_CONTINUES = re.compile(r"(?:[➡➨➔➜➝➞➙➛→⇒⇨—―–、,]\s*)[\s" + _MARKS + r"]*$")
_TRAIL_DASH = re.compile(r"\s*[—―–]+(?=[\s" + _MARKS + r"]*$)")
_LEAD_DASH = re.compile(r"^\s*[-‐‑]\s*(?=\S)")
_PAREN = re.compile(r"\([^()]*\)")
# (万里花(まりか)) 처럼 읽는 법이 들어간 라벨도 화자 라벨로 읽도록 한 단계 중첩 괄호를 허용합니다.
_PAREN_LABEL = re.compile(r"\(((?:[^()]|\([^()]*\)){1,20})\)\s*")
_DOUBLE_PAREN = re.compile(r"\(\(([^()]*)\)\)")
# 여러 줄에 걸친 ((회상 대사))는 첫 줄 앞에 "((", 마지막 줄 끝에 "))"만 남습니다.
_OPEN_DOUBLE_PAREN = re.compile(r"^([\s" + _MARKS + r"]*)\(\(\s*")
_CLOSE_DOUBLE_PAREN = re.compile(r"\s*\)\)([\s" + _MARKS + r"]*)$")
_COLON_LABEL = re.compile(r"([^\s()「」『』:、。!?…・" + _MARKS + r"]{1,12}):\s*")
_SFX_LABEL = re.compile(r"音|拍手|笑|泣き|息|悲鳴|歓声|ため息|咳|どよめき|ざわめき|BGM|曲|音楽|鳴き|響き|咆哮|唸り|吠え|叫び|ハミング|鼻歌")
_SCREEN_STYLE = re.compile(r"sign|title|screen|caption|card|place|location|telop|テロップ|看板|タイトル", re.I)
_SONG_STYLE = re.compile(r"^(?:op|ed)(?:$|[\s_\-\d])|song|kara|lyric|歌", re.I)
_ASS_DRAWING = re.compile(r"\\p[1-9]")
# 중국어·일본어 이중 자막([CHS, JPN] 등)의 중국어 줄을 가려내는 데 씁니다.
# 일본어에서 쓰지 않는 간체자만 모았습니다. (来·会·当·机·里·了·的처럼 일본어에도 있는 글자는 넣지 않습니다)
_SIMPLIFIED = re.compile(
    "[这们说时吗为东书车见长问间开关难还进过对话认识让请谁给经现实觉头买卖带样爱专业务"
    "试仅译轴压护鹅么骗颗娇摇赢梦动从边该发处应变总约气钱饭师乐听语读调谢阳阴图团园远运单亲]"
)
_CHINESE_STYLE_NAME = re.compile(r"(?:^|[_\-\s.])(?:ch|chs|cht|chi|cn|sc|tc|zh)(?:$|[_\-\s.\d])|中", re.I)
_JP_STYLE_NAME = re.compile(r"(?:^|[_\-\s.])(?:jp|jpn|jap|ja)(?:$|[_\-\s.\d])|日", re.I)
# 중국어 자막 제작팀의 안내문·스태프 명단입니다. (本字幕由喵萌奶茶屋制作…, 翻译：… 校对：… 时轴：…)
_FANSUB = re.compile(
    r"字幕[组組]|本字幕|[仅僅]供|禁止商用|商[业業]用途|喵萌|奶茶屋"
    r"|(?:翻[译譯]|校[对對]|[时時]轴|時軸|后期|[压壓]制|日校|[听聽][译譯]|[监監]制|特效|片源|[润潤]色)\s*[:：]"
)
# 이중 자막으로 볼 중국어 스타일 줄의 최소 비율입니다. 일본어 자막에 중국어 스태프 줄만 섞인 경우와 구분합니다.
_BILINGUAL_RATIO = 0.3
_ASS_TOKEN = re.compile(r"(\{[^{}]*\}|\\N|\\n|\\h)")
_SRT_TOKEN = re.compile(r"(<[^<>]*>|\{[^{}]*\})")


class Part:
    __slots__ = ("text", "who", "kind", "italic", "cont", "ko")

    def __init__(self, text, who, kind, italic):
        self.text = text
        self.who = who
        self.kind = kind
        self.italic = italic
        self.cont = False
        self.ko = ""


class Event:
    __slots__ = ("start", "end", "style", "segments")

    def __init__(self, start, end, style, segments):
        self.start = start
        self.end = end
        self.style = style
        self.segments = segments

    def parts(self):
        return [part for segment in self.segments for part in segment]


_LATIN = re.compile(r"[A-Za-z]")


def has_japanese(text):
    return _JP.search(text or "") is not None


def needs_translation(text, lang="ja"):
    """원문 언어(lang) 기준으로 번역할 글자가 있는지 확인합니다. ja: 일본어, en: 영어"""
    if lang == "en":
        return _LATIN.search(text or "") is not None
    return has_japanese(text)


def has_kana(text):
    return _KANA.search(text or "") is not None


def _mark(text):
    for source, marker in _SOURCE_MARKS.items():
        text = text.replace(source, marker)
    return text


def _ass_seconds(value):
    match = re.match(r"^\s*(\d+):(\d+):(\d+)(?:[.,](\d+))?", value)
    if not match:
        return 0.0
    hours, minutes, seconds, fraction = match.groups()
    total = int(hours) * 3600 + int(minutes) * 60 + int(seconds)
    if fraction:
        total += int(fraction) / (10 ** len(fraction))
    return float(total)


def _normalize_newlines(text):
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _new_group(groups, order, start, end):
    key = (start, end)
    group = groups.get(key)
    if group is None:
        group = {
            "start": start,
            "end": end,
            "seconds": _ass_seconds(start),
            "index": len(order),
            "entries": [],
        }
        groups[key] = group
        order.append(group)
    return group


def _plain(text):
    return re.sub("[" + _MARKS + "]", "", text or "")


def _is_chinese(text):
    """가나가 없고 일본어에서 쓰지 않는 간체자가 들어간 줄이면 중국어로 봅니다.
    한자만 있는 일본어 대사(朝, 了解!)는 간체자가 없으므로 남습니다."""
    plain = _plain(text)
    return _KANA.search(plain) is None and _SIMPLIFIED.search(plain) is not None


def _chinese_styles(rows):
    """rows: (스타일 이름, [(줄, 색)]) 목록. 통째로 뺄 중국어 스타일 이름 집합을 돌려줍니다.
    가나가 거의 없고(10% 이하) 간체자 줄이 있거나 이름이 Dial_CH 처럼 중국어를 나타내는 스타일이 대상입니다.
    중국어 스타일이 대사의 상당 부분이면 이중 자막으로 보고, 가나가 한 줄도 없는 나머지 스타일
    (중국어 부제 등)도 뺍니다. 이름이 Dial_JP 처럼 일본어를 나타내는 스타일은 남깁니다."""
    stats = {}
    for style, lines in rows:
        for text, _color in lines:
            plain = _plain(text).strip()
            if not plain:
                continue
            item = stats.setdefault(style, [0, 0, 0])  # 줄 수, 가나 줄, 간체자 줄
            item[0] += 1
            if _KANA.search(plain):
                item[1] += 1
            elif _SIMPLIFIED.search(plain):
                item[2] += 1
    chinese = {
        style for style, (total, kana, simplified) in stats.items()
        if kana <= total * 0.1 and (simplified or _CHINESE_STYLE_NAME.search(style))
    }
    all_lines = sum(item[0] for item in stats.values())
    chinese_lines = sum(stats[style][0] for style in chinese)
    if chinese and chinese_lines >= all_lines * _BILINGUAL_RATIO:
        chinese |= {
            style for style, (_total, kana, _simplified) in stats.items()
            if kana == 0 and not _JP_STYLE_NAME.search(style)
        }
    return chinese


def _has_fansub(lines):
    """중국어 자막 제작팀 안내문·스태프 명단이 들어간 자막 줄인지 확인합니다. 이런 줄은 통째로 뺍니다."""
    return any(_FANSUB.search(_plain(text)) for text, _color in lines)


def _drop_chinese_lines(lines, dropped):
    """한 자막 줄 안에 일본어와 중국어가 \\N 으로 함께 있으면 중국어 줄만 뺍니다."""
    kept = [(text, color) for text, color in lines if not _is_chinese(text)]
    if len(kept) < len(lines):
        dropped["chinese"] += 1
    return kept


def _finish_groups(order, count, kept, dropped):
    raws = []
    for group in order:
        entries = sorted(group["entries"], key=lambda entry: entry["sort"])
        lines = []
        for entry in entries:
            lines.extend((text, color, entry["name"]) for text, color in entry["lines"])
        raws.append({
            "start": group["start"],
            "end": group["end"],
            "seconds": group["seconds"],
            "index": group["index"],
            "lines": lines,
            "screen": all(entry["screen"] for entry in entries),
            "song": any(entry["song"] for entry in entries),
        })
    raws.sort(key=lambda raw: (raw["seconds"], raw["index"]))
    return raws, {
        "source": count,
        "merged": kept - len(raws),
        "chinese": dropped["chinese"],
        "fansub": dropped["fansub"],
    }


def _ass_text_lines(raw):
    pos = None
    color = None
    karaoke = False
    lines = []
    buffer = []
    line_color = None
    for token in _ASS_TOKEN.split(raw):
        if token == "":
            continue
        if token == "\\N":
            lines.append(("".join(buffer), line_color))
            buffer = []
            line_color = None
            continue
        if token in ("\\n", "\\h"):
            buffer.append(" ")
            continue
        if token.startswith("{") and token.endswith("}"):
            if pos is None:
                found = re.search(r"\\(?:pos|move)\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)", token)
                if found:
                    pos = (float(found.group(1)), float(found.group(2)))
            for value in re.findall(r"\\1?c&H([0-9A-Fa-f]+)&?", token):
                color = value.upper().lstrip("0") or "0"
            for value in re.findall(r"\\i([01])(?!\d)", token):
                buffer.append(_ITALIC_OPEN if value == "1" else _ITALIC_CLOSE)
            if re.search(r"\\[kK][fo]?\d", token):
                karaoke = True
            continue
        if line_color is None and token.strip():
            line_color = color
        buffer.append(_mark(token))
    lines.append(("".join(buffer), line_color))
    return lines, pos, karaoke


def parse_ass(text):
    section = ""
    fields = None
    rows = []
    count = 0
    for line in _normalize_newlines(text).split("\n"):
        stripped = line.strip()
        header = re.match(r"^\[(.+)\]$", stripped)
        if header:
            section = header.group(1).strip().lower()
            continue
        if section != "events":
            continue
        if stripped.lower().startswith("format:"):
            fields = [field.strip().lower() for field in stripped[7:].split(",")]
            continue
        dialogue = re.match(r"^dialogue\s*:\s?(.*)$", stripped, re.IGNORECASE)
        if not dialogue:
            continue
        names = fields if fields and "text" in fields else _DEFAULT_ASS_FIELDS
        values = dialogue.group(1).split(",", len(names) - 1)
        if len(values) < len(names):
            continue
        row = dict(zip(names, values))
        count += 1
        body = row.get("text", "")
        if _ASS_DRAWING.search(body):
            continue
        lines, pos, karaoke = _ass_text_lines(body)
        rows.append((row, lines, pos, karaoke))

    chinese_styles = _chinese_styles([(row.get("style", "").strip(), lines) for row, lines, _pos, _karaoke in rows])
    dropped = {"chinese": 0, "fansub": 0}
    groups = {}
    order = []
    kept = 0
    for row, lines, pos, karaoke in rows:
        style = row.get("style", "").strip()
        name = row.get("name", "").strip()
        if _has_fansub(lines):
            dropped["fansub"] += 1
            continue
        if style in chinese_styles:
            dropped["chinese"] += 1
            continue
        lines = _drop_chinese_lines(lines, dropped)
        if not lines:
            continue
        kept += 1
        group = _new_group(groups, order, row.get("start", "").strip(), row.get("end", "").strip())
        x, y = pos if pos else (0.0, 1e9)
        group["entries"].append({
            "sort": (y, x, len(group["entries"])),
            "lines": lines,
            "name": name,
            "screen": bool(_SCREEN_STYLE.search(style) or _SCREEN_STYLE.search(name)),
            "song": bool(karaoke or _SONG_STYLE.search(style)),
        })
    return _finish_groups(order, count, kept, dropped)


def _srt_line(raw, color):
    buffer = []
    for token in _SRT_TOKEN.split(html.unescape(raw)):
        if token == "":
            continue
        if token.startswith("<") and token.endswith(">"):
            tag = token.lower().replace(" ", "")
            if tag == "<i>":
                buffer.append(_ITALIC_OPEN)
            elif tag == "</i>":
                buffer.append(_ITALIC_CLOSE)
            found = re.search(r"color=[\"']?#?([0-9a-z]+)", tag)
            if found:
                color = found.group(1).upper()
            continue
        if token.startswith("{") and token.endswith("}"):
            for value in re.findall(r"\\i([01])(?!\d)", token):
                buffer.append(_ITALIC_OPEN if value == "1" else _ITALIC_CLOSE)
            continue
        buffer.append(_mark(token))
    return "".join(buffer), color


def parse_srt(text):
    groups = {}
    order = []
    count = 0
    kept = 0
    dropped = {"chinese": 0, "fansub": 0}
    for block in re.split(r"\n[ \t]*\n", _normalize_newlines(text).strip()):
        lines = block.split("\n")
        time_index = None
        for index, line in enumerate(lines[:3]):
            if "-->" in line:
                time_index = index
                break
        if time_index is None:
            continue
        timing = re.match(r"^\s*(\S+)\s*-->\s*(\S+)", lines[time_index])
        if not timing:
            continue
        count += 1
        color = None
        body = []
        for line in lines[time_index + 1:]:
            if line.strip() == "":
                continue
            marked, color = _srt_line(line, color)
            body.append((marked, color))
        # SRT 에는 스타일이 없으므로 줄 단위로만 중국어를 뺍니다.
        if _has_fansub(body):
            dropped["fansub"] += 1
            continue
        had_body = bool(body)
        body = _drop_chinese_lines(body, dropped)
        if had_body and not body:
            continue
        kept += 1
        group = _new_group(groups, order, timing.group(1), timing.group(2))
        group["entries"].append({
            "sort": (0, 0, len(group["entries"])),
            "lines": body,
            "name": "",
            "screen": False,
            "song": False,
        })
    return _finish_groups(order, count, kept, dropped)


def _clean_spaces(text):
    return re.sub(r"\s+", " ", text).strip()


def _paren_depth(text):
    text = unicodedata.normalize("NFKC", text)
    return text.count("(") - text.count(")")


def _join_split_parens(lines, sep, lookahead=2):
    """（エリザベートの\\Nハミング） 처럼 줄바꿈으로 나뉜 괄호를 한 줄로 합칩니다.
    괄호가 lookahead 줄 안에서 닫힐 때만 합치고, 끝내 닫히지 않으면 원래 줄을 그대로 둡니다."""
    merged = []
    index = 0
    while index < len(lines):
        text, color, name = lines[index]
        depth = _paren_depth(text)
        end = index
        if depth > 0:
            for ahead in range(index + 1, min(len(lines), index + 1 + lookahead)):
                depth += _paren_depth(lines[ahead][0])
                if depth <= 0:
                    end = ahead
                    break
        if end > index:
            text = sep.join(line[0].strip() for line in lines[index:end + 1])
        merged.append((text, color, name))
        index = end + 1
    return merged


class _Builder:
    def __init__(self, keep_lyrics, lang="ja"):
        self.keep_lyrics = keep_lyrics
        self.lang = lang
        self.state = {"inner": False, "voice": False, "italic": False}
        self.removed = 0

    def _mode(self):
        if self.state["inner"]:
            return KIND_INNER
        if self.state["voice"]:
            return KIND_VOICE
        if self.state["italic"]:
            return KIND_ITALIC
        return None

    def _walk(self, text):
        runs = []
        buffer = []
        mode = self._mode()
        for char in text:
            action = _MARK_ACTIONS.get(char)
            if action is None:
                buffer.append(char)
                continue
            piece = _clean_spaces("".join(buffer))
            if piece:
                runs.append((piece, mode))
            buffer = []
            self.state[action[0]] = action[1]
            mode = self._mode()
        piece = _clean_spaces("".join(buffer))
        if piece:
            runs.append((piece, mode))
        return runs

    def _line(self, text):
        text = unicodedata.normalize("NFKC", text)
        # ((대사)) 형태의 이중 괄호만 벗깁니다. "))"를 무조건 지우면 (万里花(まりか)) 의 닫는 괄호가 사라집니다.
        text = _DOUBLE_PAREN.sub(r"\1", text)
        # 짝이 다른 줄에 있는 줄 앞 "((", 줄 끝 "))"도 벗깁니다. 괄호 수가 맞는 (万里花(まりか)) 는 건드리지 않습니다.
        if text.count("(") > text.count(")"):
            text = _OPEN_DOUBLE_PAREN.sub(r"\1", text)
        elif text.count(")") > text.count("("):
            text = _CLOSE_DOUBLE_PAREN.sub(r"\1", text)
        dash = False
        lead = _LEAD_DASH.match(text)
        if lead:
            dash = True
            text = text[lead.end():]

        prefix = re.match(r"^[\s" + _MARKS + r"]*", text).group(0)
        rest = text[len(prefix):]
        label = ""
        # 영어 자막의 (sighs) 같은 괄호는 화자가 아니라 효과음 설명이므로 라벨로 보지 않습니다.
        found = _PAREN_LABEL.match(rest) if self.lang != "en" else None
        if found and not _SFX_LABEL.search(found.group(1)):
            label = _PAREN.sub("", found.group(1)).strip() or found.group(1).strip()
            rest = rest[found.end():]
        else:
            found = _COLON_LABEL.match(rest)
            if found and re.search(r"[^\d\s]", found.group(1)):
                label = found.group(1).strip()
                rest = rest[found.end():]
        text = prefix + rest

        song = _LYRICS.search(text) is not None
        while _PAREN.search(text):
            text = _PAREN.sub("", text)
        cont = _CONTINUES.search(text) is not None
        text = _TRAIL_DASH.sub("", text)
        text = _ARROWS.sub(" ", text)
        if song:
            text = _LYRICS.sub(" ", text)
        return label, dash, text, cont, song

    def event(self, raw):
        self.state["italic"] = False
        segments = []
        pending_label = ""
        last_cont = False
        has_song = False
        lines = _join_split_parens(raw["lines"], " " if self.lang == "en" else "")
        for text, color, name in lines:
            label, dash, cleaned, cont, song = self._line(text)
            runs = self._walk(cleaned)
            if song or raw["song"]:
                if not self.keep_lyrics:
                    if runs:
                        self.removed += 1
                    continue
                has_song = True
            label = label or pending_label
            if not runs:
                if label:
                    pending_label = label
                elif text.strip():
                    self.removed += 1
                continue
            pending_label = ""
            who = label or name
            current = segments[-1] if segments else None
            if (
                current is None
                or dash
                or (who and who != current["who"])
                or (not who and color != current["color"])
            ):
                current = {"who": who, "color": color, "runs": []}
                segments.append(current)
            for piece, mode in runs:
                if current["runs"] and current["runs"][-1][1] == mode:
                    current["runs"][-1][0] += " " + piece
                else:
                    current["runs"].append([piece, mode])
            last_cont = cont

        built = []
        for segment in segments:
            parts = []
            for piece, mode in segment["runs"]:
                piece = _clean_spaces(piece)
                if not piece:
                    continue
                if raw["screen"]:
                    kind = KIND_SCREEN
                elif has_song:
                    kind = KIND_LYRICS
                else:
                    kind = mode or KIND_DIALOGUE
                part = Part(piece, segment["who"], kind, mode is not None)
                if not needs_translation(piece, self.lang):
                    part.ko = polish(piece)
                parts.append(part)
            if parts:
                built.append(parts)
        if not built:
            return None
        built[-1][-1].cont = last_cont
        style = "TopCenter" if raw["screen"] else "BottomCenter"
        return Event(raw["start"], raw["end"], style, built)


def build_events(raws, keep_lyrics=False, lang="ja"):
    builder = _Builder(keep_lyrics, lang)
    events = []
    for raw in raws:
        event = builder.event(raw)
        if event is not None:
            events.append(event)
    return events, builder.removed


def polish(text, keep_break=False):
    """번역문을 자막 출력 규칙에 맞게 다듬습니다.

    keep_break 가 참이면 AI 가 넣은 줄바꿈 위치를 BREAK 로 남겨 _wrap 이 후보로 쓰게 합니다.
    """
    value = "" if text is None else str(text)
    value = value.replace(BREAK, " ").replace("⸩", "")
    value = re.sub(r"\{[^{}]*\}", "", value)
    value = re.sub(r"</?[A-Za-z][^<>]*>", "", value)
    for token in ("\r\n", "\\N", "\\n", "\r"):
        value = value.replace(token, "\n")
    value = value.replace("\\h", " ").replace("\n", BREAK if keep_break else " ")
    for char in _MARKS + "《》≪≫＜＞":
        value = value.replace(char, "")
    pairs = (
        ("「", '"'), ("」", '"'), ("『", "'"), ("』", "'"), ("“", '"'), ("”", '"'),
        ("！", "!"), ("？", "?"), ("　", " "), ("，", ","), ("、", ","), ("。", "."),
        ("…", "..."), ("‥", ".."), ("・・・", "..."), ("{", "("), ("}", ")"), ("\\", ""),
    )
    for source, target in pairs:
        value = value.replace(source, target)
    value = re.sub(r"[～〜~]+", "", value)
    value = _ARROWS.sub(" ", value)
    value = _LYRICS.sub("", value)
    value = re.sub(r"\.{4,}", "...", value)
    value = re.sub(r"\s+", " ", value).strip()
    value = re.sub(r"\s+([,!?]|\.(?!\.))", r"\1", value)
    if BREAK in value:
        value = re.sub(r"\s*" + BREAK + r"[\s" + BREAK + r"]*", BREAK, value)
        # 문장부호 바로 앞의 줄바꿈은 문장부호 뒤로 옮깁니다.
        value = re.sub(BREAK + r"([,!?]+|\.{1,3})\s*", r"\1" + BREAK, value)
        value = value.strip(BREAK + " ")
    if not value:
        return ""
    # 말줄임(...)은 두고, 대사 끝의 마침표 하나만 뺍니다. 따옴표 앞에 붙은 경우도 같습니다.
    value = re.sub(r"(?<!\.)\.(?!\.)([\"')\]]*)$", r"\1", value)
    if value.endswith(".") and not value.endswith(".."):
        value = value[:-1].rstrip()
    return value


# ---------------------------------------------------------------- 줄바꿈
# 두 줄로 나눌 때 한 덩어리로 읽혀야 하는 말 사이(꾸미는 말+꾸밈받는 말, 관형형+의존명사,
# 수+단위, 본용언+보조용언)에서는 끊지 않도록 감점합니다.
_QUOTES = "\"'()[]"
# 줄 끝에 오면 말이 쉬는 곳이라 끊기 좋은 문장부호와 가산점입니다.
_PUNCT_BONUS = (("...", 4), ("?", 5), ("!", 5), (".", 5), (",", 5))
# 줄 끝에 홀로 남으면 다음 줄로 이어 읽어야 하는 접속어입니다.
_CONJUNCTIONS = frozenset("하지만 그런데 그리고 그래서 그러니까 그러면 그럼 근데 그래도 그러나 게다가 그리고는 왜냐면 왜냐하면".split())
# 이름 뒤에 붙는 호칭이라 줄 첫머리에 홀로 오면 어색한 말입니다.
_HONORIFIC = re.compile(r"^(?:씨|님|짱|쨩|군|양|선배|선생|선생님|공|경)(?:[이가은는을를도의께에]|에게|한테|이랑|랑|하고|이야|야|예요|이에요)?$")
# 뒤 낱말을 꾸미거나 수식하는 말이라 줄 끝에 홀로 남으면 어색한 낱말입니다.
_PRE_MODIFIERS = frozenset(
    "이 그 저 이런 그런 저런 이런저런 어떤 무슨 웬 새 헌 갓 온 전 각 모든 별별 "
    "한 두 세 네 다섯 여섯 일곱 여덟 아홉 열 몇 첫 "
    "확 안 못 좀 더 덜 잘 꼭 딱 막 꽤 참 또 늘 다 퍽 쭉 꽉 푹 싹 "
    "너무 아주 매우 무척 완전 정말 진짜 엄청 되게 제일 가장 훨씬 조금 많이 별로 전혀 절대 "
    "그냥 이제 아직 벌써 이미 계속 바로 다시 먼저 일단 서로 함께 항상 자주 가끔 "
    "이렇게 그렇게 저렇게 어떻게 아무 아무런 대체 도대체 혹시 설마 만약".split()
)
# 관형형(-ㄴ/-ㄹ/-는/-던) 뒤에 와서 앞말과 붙어 읽히는 의존명사와 그 준말입니다.
_DEPENDENT_NOUN = re.compile(
    r"^(?:것|거|건|걸|게|겁|수|리|줄|때|데|듯|만큼|뿐|척|체|채|적|바|터|텐|테|뻔|법|셈|김|탓|"
    r"대로|동안|중|모양|정도|참|무렵|지경|따위|덕분|때문|뒤|후|순간)"
)
# 앞의 본용언과 붙어 읽히는 보조용언입니다. (먹어 버렸어, 해 줘, 가고 싶어, 좋지 않아)
_AUXILIARY = re.compile(r"^(?:버리|버렸|버려|버린|보|봐|봤|본|볼|주|줘|줬|준|줄|드리|드려|드렸|놓|놔|놨|두|둬|뒀|있|싶|않|말|못하|못해|져|졌)")
_AUX_LEFT_END = tuple("아어여워와해고게지")
# 이 낱말로 끝나면 절이 끝나는 곳이라 끊기 자연스럽습니다.
_CLAUSE_ENDS = ("는데", "은데", "지만", "니까", "으니", "면서", "어서", "아서", "해서", "라서", "려고", "도록", "는지", "면")


def _has_final(syllable, finals):
    """한글 음절의 받침이 finals(받침 번호) 중 하나인지 확인합니다. (ㄴ=4, ㄹ=8)"""
    code = ord(syllable) - 0xAC00
    return 0 <= code < 11172 and code % 28 in finals


def _pause_bonus(word, next_word):
    """문장부호로 끝나 말이 쉬는 낱말이면 가산점을 돌려줍니다. 더듬는 말(서... 서운할)은 0입니다."""
    for mark, bonus in _PUNCT_BONUS:
        if word.endswith(mark):
            core = word.rstrip(".,?!").strip(_QUOTES)
            if len(core) == 1 and next_word.strip(_QUOTES).startswith(core):
                return 0
            return bonus
    return 0


def _break_score(left, right, model):
    """left|right 로 나눌 때의 점수입니다. 낮을수록 좋습니다.

    두 줄 중 긴 줄의 길이를 기본으로, 한 줄이 너무 길거나 짧으면 감점하고,
    문장부호·절 끝·AI 가 고른 위치는 가산점, 한 덩어리로 읽히는 말 사이는 감점합니다.
    """
    longer = max(len(left), len(right))
    shorter = min(len(left), len(right))
    score = longer + max(0, longer - MAX_LINE)
    if shorter < 4:
        score += 10
    elif shorter < 7:
        score += 2
    if model:
        score -= _MODEL_BREAK_BONUS

    words = left.split(" ")
    last_raw = words[-1]
    first_raw = right.split(" ")[0]
    bonus = _pause_bonus(last_raw, first_raw)
    if bonus:
        return score - bonus
    last = last_raw.strip(_QUOTES)
    first = first_raw.strip(_QUOTES).rstrip(".,?!")
    if not last or not first:
        return score

    penalty = 0
    # 첫 줄의 문장부호 뒤에 다음 말의 첫머리만 짧게 남기지 않습니다. (루퍼스 님, 마차\N준비가)
    for index in range(len(words) - 2, -1, -1):
        if _pause_bonus(words[index], words[index + 1]):
            if index + 2 == len(words):
                penalty = 6
            break
    if last in _PRE_MODIFIERS:
        penalty = max(penalty, 12)
    if last in _CONJUNCTIONS:
        penalty = max(penalty, 8)
    if last[-1].isdigit():
        penalty = max(penalty, 12)
    if _has_final(last[-1], (4, 8)) and _DEPENDENT_NOUN.match(first):
        penalty = max(penalty, 15)
    if _DEPENDENT_NOUN.match(last) and re.match(r"^(?:있|없|같|알|몰)", first):
        penalty = max(penalty, 10)
    if first.startswith("같"):
        penalty = max(penalty, 12)
    if _HONORIFIC.match(first):
        penalty = max(penalty, 12)
    if last.endswith(_AUX_LEFT_END) and _AUXILIARY.match(first):
        penalty = max(penalty, 8)
    if len(last) == 1 and not _DEPENDENT_NOUN.match(last):
        penalty = max(penalty, 6)
    if not penalty and last.endswith(_CLAUSE_ENDS):
        score -= 3
    return score + penalty


def _wrap(runs):
    chars = []
    for index, (text, italic) in enumerate(runs):
        if index > 0:
            chars.append((" ", italic and runs[index - 1][1]))
        chars.extend((char, italic) for char in text)
    plain = "".join(char for char, _italic in chars)

    def unbreak(row):
        return [(" " if char == BREAK else char, italic) for char, italic in row]

    if len(plain.replace(BREAK, "")) <= MAX_LINE:
        return [unbreak(chars)]

    flat = plain.replace(BREAK, " ")
    best = None
    for index, char in enumerate(plain):
        if char not in (" ", BREAK):
            continue
        left = flat[:index].strip()
        right = flat[index + 1:].strip()
        if not left or not right:
            continue
        score = _break_score(left, right, char == BREAK)
        if best is None or score < best[0]:
            best = (score, index)
    if best is None:
        return [unbreak(chars)]
    return [unbreak(chars[:best[1]]), unbreak(chars[best[1] + 1:])]


def _render_line(chars, italic_open, italic_close):
    groups = []
    for char, italic in chars:
        if groups and groups[-1][1] == italic:
            groups[-1][0].append(char)
        else:
            groups.append([[char], italic])
    output = []
    for letters, italic in groups:
        text = "".join(letters)
        if not italic or text.strip() == "":
            output.append(text)
            continue
        lead = text[:len(text) - len(text.lstrip())]
        tail = text[len(text.rstrip()):]
        output.append(lead + italic_open + text.strip() + italic_close + tail)
    return re.sub(r"\s+", " ", "".join(output)).strip()


def _layout(event, italic_open, italic_close):
    segments = []
    for parts in event.segments:
        runs = [(part.ko, part.italic) for part in parts if part.ko]
        if runs:
            segments.append(runs)
    if not segments:
        return []
    if len(segments) == 1:
        rows = _wrap(segments[0])
        return [_render_line(row, italic_open, italic_close) for row in rows]

    lines = []
    for index, runs in enumerate(segments):
        chars = []
        for position, (text, italic) in enumerate(runs):
            if position > 0:
                chars.append((" ", italic and runs[position - 1][1]))
            chars.extend((" " if char == BREAK else char, italic) for char in text)
        line = _render_line(chars, italic_open, italic_close)
        lines.append(("- " + line) if index > 0 else line)
    return lines


_ASS_TIME = re.compile(r"^\d+:\d{2}:\d{2}\.\d{2}$")


def _ass_time(value):
    """ASS 시간 형식(H:MM:SS.cc)으로 맞춥니다. SRT 시간(00:01:02,345)을 ASS 로 바꿀 때 씁니다."""
    value = str(value).strip()
    if _ASS_TIME.match(value):
        return value
    centis = int(round(_ass_seconds(value) * 100))
    hours, rest = divmod(centis, 360000)
    minutes, rest = divmod(rest, 6000)
    seconds, centis = divmod(rest, 100)
    return "%d:%02d:%02d.%02d" % (hours, minutes, seconds, centis)


def render_ass(events):
    output = [ASS_HEADER.rstrip("\n")]
    warnings = []
    for event in events:
        lines = _layout(event, "{\\i1}", "{\\i0}")
        if not lines:
            continue
        if len(lines) > 2:
            warnings.append("%d줄 자막: %s ~ %s" % (len(lines), event.start, event.end))
        output.append(
            "Dialogue: 0,%s,%s,%s,,0,0,0,,%s"
            % (_ass_time(event.start), _ass_time(event.end), event.style, "\\N".join(lines))
        )
    return "\n".join(output) + "\n", warnings


def render_srt(events):
    blocks = []
    warnings = []
    for event in events:
        lines = _layout(event, "<i>", "</i>")
        if not lines:
            continue
        if len(lines) > 2:
            warnings.append("%d줄 자막: %s ~ %s" % (len(lines), event.start, event.end))
        blocks.append("%d\n%s --> %s\n%s" % (len(blocks) + 1, event.start, event.end, "\n".join(lines)))
    return "\n\n".join(blocks) + "\n", warnings
