"""Mascot catalog shared with Prism Studio (17 animals x 3 art styles)."""

ANIMALS = {
    "aby": ("阿比西尼亚猫", "Abyssinian"),
    "devon": ("德文卷毛猫", "Devon Rex"),
    "ragdoll": ("布偶猫", "Ragdoll"),
    "bluegold": ("蓝金渐层猫", "Blue-Golden British Shorthair"),
    "siamese": ("暹罗猫", "Siamese"),
    "mainecoon": ("缅因猫", "Maine Coon"),
    "tuxedo": ("奶牛猫", "Tuxedo Cat"),
    "bengal": ("孟加拉豹猫", "Bengal"),
    "ginger": ("大橘猫", "Ginger Tabby"),
    "giraffe": ("长颈鹿", "Giraffe"),
    "tiger": ("老虎", "Tiger"),
    "golden": ("金毛", "Golden Retriever"),
    "shepherd": ("德牧", "German Shepherd"),
    "snowleopard": ("雪豹", "Snow Leopard"),
    "cheetah": ("猎豹", "Cheetah"),
    "cheetahcub": ("小猎豹", "Cheetah Cub"),
    "dachshund": ("长毛腊肠", "Long-haired Dachshund"),
}
AVATAR_STYLES = {
    "matte": ("哑光微雕", "Matte miniature"),
    "print": ("专色版画", "Spot-color print"),
    "planar": ("几何切面", "Planar facets"),
}


def avatar_url(animal_id: str, style: str) -> str:
    return f"/avatars/cats/bust_{style}_{animal_id}.png"


def catalog() -> dict:
    return {
        "animals": [{"id": k, "name": {"zh": v[0], "en": v[1]}} for k, v in ANIMALS.items()],
        "styles": [{"id": k, "name": {"zh": v[0], "en": v[1]}} for k, v in AVATAR_STYLES.items()],
    }
