# Display firmware - third-party components

## Fonts (SIL Open Font License 1.1)

Since 2026-11-10 every bitmap font in the panel firmware is generated from openly licensed
fonts; none of them comes from a Windows font (for text drawn into pictures see below).

| Fonts in the firmware | Source font | Copyright | Licence |
|---|---|---|---|
| Latin text (ids 0, 1, 2, 3, 5, 6, 7, 8, 14, 15, 16) | Barlow Regular, Barlow SemiBold | Copyright 2017 The Barlow Project Authors (https://github.com/jpt/barlow) | SIL OFL 1.1, `OFL-Barlow.txt` |
| Chinese text and the general UI font (ids 4, 9, 10, 11, 12, 13, 17) | Noto Sans CJK SC Regular, Bold - subset to the characters used and converted to TrueType outlines with a `gasp` table for grayscale rendering, renamed "Noto Sans CJK SC Arco" | (c) 2014-2021 Adobe (http://www.adobe.com/) | SIL OFL 1.1, `OFL-NotoCJK.txt` |

The modified Noto font is a derivative under the OFL: it keeps the OFL, declares no Reserved
Font Name conflict (the Noto CJK licence names none) and is not sold on its own.

## Text in pictures

Some pictures carry text: the title, and words that read the same in every language. It is
part of the picture, not a font. Since display 0.6.10 every such text is rendered with openly
licensed fonts as well:

| Text | Rendered with |
|---|---|
| Latin words and short phrases (for example "Bookworm Edition", units, "Klipper"), the on-screen keyboard's key caps and the screensaver's "zzz" | Barlow Regular, Barlow SemiBold (SIL OFL 1.1, above) |
| The title "ARCO UNBOUND" | Barlow Black Italic (Copyright 2017 The Barlow Project Authors, SIL OFL 1.1, `OFL-Barlow.txt`) |
| Chinese text in pictures | Noto Sans CJK SC and Noto Sans CJK TC, Regular and Bold, unmodified ((c) 2014-2021 Adobe, SIL OFL 1.1, `OFL-NotoCJK.txt`) |

Up to display 0.6.9 the title and some of these words were finished images made with two fonts
supplied with Microsoft Windows (Bahnschrift, Arial Black). Display 0.6.10 replaced those
pictures; the firmware holds no picture made with them any more.
