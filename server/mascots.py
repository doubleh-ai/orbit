"""Mascot catalog powered by doubleh-companions, using the cel art style."""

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
    "iggy": ("小灵缇", "Italian Greyhound"),
    "schnauzer": ("雪纳瑞", "Miniature Schnauzer"),
    "westie": ("西高地白梗", "West Highland White Terrier"),
    "polarbear": ("北极熊", "Polar Bear"),
}
AVATAR_STYLES = {
    "cel": ("灵动国漫", "Cel companion"),
}


def avatar_url(animal_id: str, style: str = "cel") -> str:
    ext = "png" if animal_id in {"schnauzer", "westie"} else "webp"
    return f"/companions/cutouts/medallion/bust_cel_{animal_id}.{ext}"


def catalog() -> dict:
    return {
        "animals": [{"id": k, "name": {"zh": v[0], "en": v[1]}} for k, v in ANIMALS.items()],
        "styles": [{"id": k, "name": {"zh": v[0], "en": v[1]}} for k, v in AVATAR_STYLES.items()],
    }
