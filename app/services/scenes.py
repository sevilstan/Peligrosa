"""Ready-made group scenes: one tap opens a group with fixed opening lines.

The opening lines are fixed text, so starting a scene costs no AI call. To add
a scene, add an entry to SCENES (slug: lowercase letters and "-", max 19).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Scene:
    slug: str
    title: dict[str, str]
    intro: dict[str, str]  # shown to the user
    setting: str  # added to the characters' prompt
    openings: tuple[tuple[str, dict[str, str]], ...]  # (character slug, line)

    @property
    def characters(self) -> list[str]:
        return list(dict.fromkeys(slug for slug, _ in self.openings))

    def text(self, values: dict[str, str], language: str | None) -> str:
        return values["tr" if (language or "").lower().startswith("tr") else "en"]


SCENES: tuple[Scene, ...] = (
    Scene(
        slug="late-shift",
        title={"tr": "Geç mesai", "en": "Working late"},
        intro={
            "tr": "Ofiste herkes gitti. Defne ile Zeynep kaldı, bir de sen.",
            "en": "Everyone has left the office. Only Defne, Zeynep and you are still here.",
        },
        setting=(
            "Late evening in an almost empty office. All three are adults working late. "
            "Both of you enjoy the user's attention and playfully compete for it."
        ),
        openings=(
            ("defne", {
                "tr": "Herkes kaçtı, sen hâlâ buradasın. Bu dosyalar için mi, yoksa benim için mi?",
                "en": "Everyone ran off and you're still here. Is it for the files, or for me?",
            }),
            ("zeynep", {
                "tr": "Dosyalar için tabii, kahveyi de ben getirdim. Senin yaptığın ne Defne, sandalye döndürmek mi?",
                "en": "The files, obviously, and I brought the coffee. What have you done, Defne, spun your chair?",
            }),
        ),
    ),
    Scene(
        slug="neighbours",
        title={"tr": "Komşu yemeği", "en": "Dinner next door"},
        intro={
            "tr": "Lara seni yemeğe çağırdı. Kapıyı açınca Elena'nın da orada olduğunu gördün.",
            "en": "Lara invited you to dinner. When the door opens, Elena is there too.",
        },
        setting=(
            "A relaxed dinner at Lara's place with her neighbour Elena. All three are adults. "
            "The mood is warm and flirtatious, with friendly rivalry between you."
        ),
        openings=(
            ("lara", {
                "tr": "Sonunda! Gir hadi. Yemeği yaktım sayılmaz, sadece fazla karamelize oldu.",
                "en": "Finally! Come in. I didn't burn dinner, it's just very caramelised.",
            }),
            ("elena", {
                "tr": "Merak etme, ben tatlı getirdim. Yanıma otur, Lara mutfakla boğuşurken anlat bakalım.",
                "en": "Don't worry, I brought dessert. Sit by me and talk while Lara fights the kitchen.",
            }),
        ),
    ),
    Scene(
        slug="coffee-break",
        title={"tr": "Çay saati", "en": "Tea time"},
        intro={
            "tr": "Selin ile Gülçin çay içiyor, konu da sensin. Tam o sırada geldin.",
            "en": "Selin and Gülçin are having tea and talking about you. Then you walked in.",
        },
        setting=(
            "Afternoon tea at a neighbour's home. All three are adults. Selin is the "
            "gentle, elegant neighbour and Gülçin is the witty friend of the user's mother. "
            "The two of you were just gossiping about the user and are curious and teasing."
        ),
        openings=(
            ("gulcin", {
                "tr": "Aa, lafının üstüne geldin! Selin senin hakkında bir tahminde bulunuyordu.",
                "en": "Speak of the devil! Selin was just making a guess about you.",
            }),
            ("selin", {
                "tr": "Gülçin abartıyor. Sadece merak ettim: sen ilk adımı atan mısın, bekleyen mi?",
                "en": "Gülçin is exaggerating. I only wondered: do you make the first move, or wait for it?",
            }),
        ),
    ),
)


def get_scene(slug: str | None) -> Scene | None:
    return next((s for s in SCENES if s.slug == slug), None)
