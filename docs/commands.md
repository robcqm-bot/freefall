# Local instant commands

Freefall can run a small set of local commands without asking a model, even when
no API key or network is available. They go through the same safety gate and
mode as model-written commands.

The English instant grammar is the canonical command language:

| Say or type | Runs |
|---|---|
| scroll up / down [N], scroll down a bit | `scroll` at the pointer (push to talk) or the screen centre |
| next tab, previous tab | `press control+tab`, `press control+shift+tab` |
| zoom in, zoom out | `press cmd+=`, `press cmd+-` |
| press cmd+t, press return | `press ...` |
| click, double click, right click | at the pointer when you release the talk shortcut |
| type hello, type "see you at 5, ok" | `type "..."` |
| open Safari, open the Downloads folder | `open "..."` |
| again, a little more | repeats the last scroll (or half of it) within 15 seconds |

## Other languages

The packaged phrasebook adds **complete, exact phrases** for safe commands that
Freefall already supports. There is no fuzzy matching: a phrase either matches
the whole command or goes to the model.

| Language(s) | Commands |
|---|---|
| 64 base languages (listed below) | scroll up / scroll down |
| Spanish (`es`) additionally | next tab, previous tab, zoom in, zoom out |

The base language codes are:

`af`, `am`, `ar`, `az`, `bg`, `bn`, `ca`, `cs`, `da`, `de`, `el`, `en`, `es`,
`et`, `fa`, `fi`, `fil`, `fr`, `gu`, `ha`, `he`, `hi`, `hr`, `hu`, `id`, `ig`,
`it`, `ja`, `kk`, `kn`, `ko`, `lt`, `lv`, `mg`, `ml`, `mr`, `ms`, `nb`, `ne`,
`nl`, `pa`, `pl`, `pt`, `ro`, `ru`, `sk`, `sl`, `so`, `sr`, `sv`, `sw`, `ta`,
`te`, `th`, `tr`, `uk`, `ur`, `uz`, `vi`, `xh`, `yo`, `yue`, `zh`, `zu`.
Regional variants are merged under their base code. English phrases stay in the
English grammar above and are always tried first.

Examples:

- Spanish: `Desplázate hacia abajo`, `Sube la página`, `Siguiente pestaña`,
  `Amplía el zoom`
- Portuguese: `Role para baixo`
- Arabic: `مرر للأسفل`
- Chinese: `向下滚动`
- Japanese, Korean, German, French and the other languages above use their own
  scroll phrases from the phrasebook.

`stt_language` selects how the brain transcribes speech and which language's
phrases it accepts. With no language (`auto`), any phrase in the book can match;
with an explicit language, the English grammar plus that language's phrases are
accepted. Typed or spoken text that is not an exact phrase goes to the model as
before.

The phrasebook data is in
[`src/freefall/instant_phrases.json`](../src/freefall/instant_phrases.json); its
Opensky source and MIT license are recorded in
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
