"""Local, best-effort redaction for sharing instructions, drafts and reviews."""

import re


REDACTED = "[…]"

# Keep labels and values on the same line. An instruction to check a booking
# number must not consume the next step in the guide.
_SEP = r"""["']?[ \t]*(?:(?:是|为|is\b)[ \t]*)?(?:[:：=#＃-][ \t]*)?["'“]?"""
_REF = (
    r"(?:订单|预订|预定|订位|订座|订票|确认|取票|票|取车|取件)(?:编号|号码|代码|号|码)"
    r"|(?<![a-z])(?:pnr|(?:order|booking|reservation|confirmation|ticket)"
    r"[ \t]+(?:(?:reference|ref\.?)(?: number)?|code|number|id|no\.?))(?![a-z])"
)
_PASSCODE = (
    r"(?:验证|门禁|取件|取车|乘车|接机|开门|取货|提取|入住)码|(?:门禁|开门|门锁)?密码"
    r"|(?<![a-z])(?:pin|otp|(?:access|door|locker|pickup|verification) code)(?![a-z])"
)
_NUMBERED = (
    r"订单|(?:酒店)?房间?号|(?:护照|身份证|证件)(?:号码?|编号)?|(?:手机|电话)(?:尾号|后[4四]位)"
    r"|(?<![a-z])(?:order|booking|reservation|confirmation|boarding pass"
    r"|room(?: number| no\.?)?|passport(?:[ _-]?(?:number|no\.?|id))?)(?![a-z])"
)
_CREDENTIAL = (
    r"(?<![a-z0-9_])(?:api[ _-]?key|(?:access[ _-]?)?token|password|secret|passport(?:[ _-]?number)?)"
    r"(?![a-z0-9_])|密码|密钥|令牌|护照号|身份证号"
)
_PERSON = (
    r"(?:(?:乘客|乘车人|乘机人|联系人|入住人|订票人|预订人|收件人)(?:姓名|名字)?|姓名)"
    r"(?:[ \t]*(?:[:：=]|是(?!否)|为|叫)[ \t]*|[ \t]+)|我叫(?![\u4e00-\u9fff]{0,5}车|的士|滴滴|司机)"
    r"|(?<![a-z])(?:(?:passenger|guest|contact|travell?er|my|full) name|emergency contact|contact person)"
    r"[ \t]*(?:[:=]|is\b)[ \t]*|(?<![a-z])(?:passenger|guest)[ \t]*[:=][ \t]*"
)

_PATTERNS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"(?:https?://|www\.)[^\s<>，。；、]+",
    r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[a-z]{2,}",
    r"(?<![a-z0-9_])(?:bearer[ \t]+|(?:sk|ghp|github_pat)[-_])[a-z0-9_-]{8,}",
    # Handle grouped values before the simpler single-token rules.
    rf"(?:身份证|证件)(?:号码?)?{_SEP}\d{{6}}[ -]\d{{8}}[ -]\d{{3}}[\dx](?!\d)",
    rf"(?:{_PASSCODE}){_SEP}\d{{2,6}}(?:[ \t]+\d{{2,6}}){{1,2}}(?!\d)",
    rf"""(?:{_CREDENTIAL})["']?[ \t]*[:：=][ \t]*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;，；。、]+)""",
    # Alphanumeric locators can be entirely letters. Only allow that form
    # with an explicit reference label, not in phrases like "Booking opens".
    rf"""(?:{_REF})(?:{_SEP}(?-i:[A-Z]{{4,12}})|[ \t]*[:：=#][ \t]*[a-z]{{6}})(?![a-z0-9_-])["'”]?""",
    rf"(?:pnr|订位码|booking ref\.?(?![a-z])){_SEP}[a-z]{{6}}(?![a-z0-9_-])",
    rf"""(?:{_REF}|{_NUMBERED}|{_PASSCODE}){_SEP}(?=[a-z0-9_-]*\d)[a-z0-9][a-z0-9_-]{{2,}}["'”]?""",
    rf"车牌(?:号码?)?{_SEP}[\u4e00-\u9fff][a-z][· -]?[a-z0-9]{{5,6}}",
    rf"(?:微信号?|wechat id){_SEP}@?[a-z][a-z0-9_-]{{4,}}",
    # A name can end at the start of another field or a redacted value.
    rf"(?:{_PERSON})(?:[\u4e00-\u9fff·]{{2,10}}(?=$|[\s，。；、,.!?;！？\[]|(?:姓名|联系人)[:：])"
    r"|[a-zÀ-ÿ'’-]+(?:[ \t]+[a-zÀ-ÿ'’-]+){0,3}(?=$|[，。；、,.!?;！？\r\n]|[ \t]+(?:at\b|\[)))",
    r"(?<![a-z])(?:passenger|guest|travell?er) name[ \t]+"
    r"(?-i:[A-ZÀ-Þ][a-zA-ZÀ-ÿ'’-]+(?:[ \t]+[A-ZÀ-Þ][a-zA-ZÀ-ÿ'’-]+){1,3})",
    # Do not treat 记住在… or 入住在… as a home address.
    r"(?:(?:家庭住址|住址|家庭地址|我家地址)(?:[ \t:：]+|是|为)|我家在|家住|我住(?!的)|(?<![记入])住在)"
    r"[^，。；、,.!?;！？\r\n]{2,100}",
    r"(?<![记入])住[^，。；、,.!?;！？\r\n]{1,48}(?:路|街|巷|弄|道)[ \t]*\d+[ \t]*号"
    r"[^，。；、,.!?;！？\r\n]{0,20}",
    r"(?:(?:home|my) address(?:[ \t]*[:：]| is\b|(?=[ \t]+\d))|i live at\b)[^，。；、,.!?;！？\r\n]{2,100}"
    r"(?:\.?,[ \t]*(?:apt\.?|unit|suite|#)[ \t]*[a-z0-9-]+)?",
    # Phone boundaries permit a sentence-ending period and adjacent CJK text.
    r"(?<!\d)\d{17}[\dx](?!\d)",
    r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d[ -]?\d{4}[ -]?\d{4}(?!\d)",
    r"(?<!\d)\+\d(?:[ ().-]{0,3}\d){7,14}(?!\d)",
    r"(?<![a-z0-9_.])(?:\(\d{3}\)[ .-]?|\d{3}[ .-]?)\d{3}[ .-]?\d{4}(?![a-z0-9_]|\.\d)",
))


def redact(value: str) -> str:
    for pattern in _PATTERNS:
        value = pattern.sub(REDACTED, value)
    return value
