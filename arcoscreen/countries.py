# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Countries offered in the first-run setup of our own panel (`country` page).

One table for both halves:
  * the panel's country dropdown (`cb_country.path`, one list per language, built by `dropdown_path`), and
  * the host: Wi-Fi regulatory domain (`wpa_cli set country XX`) and the default time zone.

Each dropdown item ends in the ISO code in brackets ("Deutschland (DE)"), so the host reads the code from the
text the panel sends (`@country:<item text>`) and does not depend on the list order.

Time zones: the host lists the zones of a country from the system's `zone1970.tab` / `zone.tab`; `TZ_DEFAULT`
is the first choice (the capital's zone, or the most populous one where that differs).
Chinese names: to be checked by a native speaker before release (same as the panel texts).
"""

LANGS = ('de', 'en', 'zh_hans', 'zh_hant', 'fr', 'es')

# code: (de, en, zh_hans, zh_hant, fr, es, default time zone)
COUNTRIES = {
    'AR': ('Argentinien', 'Argentina', '阿根廷', '阿根廷', 'Argentine', 'Argentina', 'America/Argentina/Buenos_Aires'),
    'AT': ('Österreich', 'Austria', '奥地利', '奧地利', 'Autriche', 'Austria', 'Europe/Vienna'),
    'AU': ('Australien', 'Australia', '澳大利亚', '澳洲', 'Australie', 'Australia', 'Australia/Sydney'),
    'BE': ('Belgien', 'Belgium', '比利时', '比利時', 'Belgique', 'Bélgica', 'Europe/Brussels'),
    'BG': ('Bulgarien', 'Bulgaria', '保加利亚', '保加利亞', 'Bulgarie', 'Bulgaria', 'Europe/Sofia'),
    'BR': ('Brasilien', 'Brazil', '巴西', '巴西', 'Brésil', 'Brasil', 'America/Sao_Paulo'),
    'CA': ('Kanada', 'Canada', '加拿大', '加拿大', 'Canada', 'Canadá', 'America/Toronto'),
    'CH': ('Schweiz', 'Switzerland', '瑞士', '瑞士', 'Suisse', 'Suiza', 'Europe/Zurich'),
    'CL': ('Chile', 'Chile', '智利', '智利', 'Chili', 'Chile', 'America/Santiago'),
    'CN': ('China', 'China', '中国', '中國', 'Chine', 'China', 'Asia/Shanghai'),
    'CZ': ('Tschechien', 'Czechia', '捷克', '捷克', 'Tchéquie', 'Chequia', 'Europe/Prague'),
    'DE': ('Deutschland', 'Germany', '德国', '德國', 'Allemagne', 'Alemania', 'Europe/Berlin'),
    'DK': ('Dänemark', 'Denmark', '丹麦', '丹麥', 'Danemark', 'Dinamarca', 'Europe/Copenhagen'),
    'EE': ('Estland', 'Estonia', '爱沙尼亚', '愛沙尼亞', 'Estonie', 'Estonia', 'Europe/Tallinn'),
    'ES': ('Spanien', 'Spain', '西班牙', '西班牙', 'Espagne', 'España', 'Europe/Madrid'),
    'FI': ('Finnland', 'Finland', '芬兰', '芬蘭', 'Finlande', 'Finlandia', 'Europe/Helsinki'),
    'FR': ('Frankreich', 'France', '法国', '法國', 'France', 'Francia', 'Europe/Paris'),
    'GB': ('Vereinigtes Königreich', 'United Kingdom', '英国', '英國', 'Royaume-Uni', 'Reino Unido', 'Europe/London'),
    'GR': ('Griechenland', 'Greece', '希腊', '希臘', 'Grèce', 'Grecia', 'Europe/Athens'),
    'HK': ('Hongkong', 'Hong Kong', '中国香港', '香港', 'Hong Kong', 'Hong Kong', 'Asia/Hong_Kong'),
    'HR': ('Kroatien', 'Croatia', '克罗地亚', '克羅埃西亞', 'Croatie', 'Croacia', 'Europe/Zagreb'),
    'HU': ('Ungarn', 'Hungary', '匈牙利', '匈牙利', 'Hongrie', 'Hungría', 'Europe/Budapest'),
    'IE': ('Irland', 'Ireland', '爱尔兰', '愛爾蘭', 'Irlande', 'Irlanda', 'Europe/Dublin'),
    'IL': ('Israel', 'Israel', '以色列', '以色列', 'Israël', 'Israel', 'Asia/Jerusalem'),
    'IN': ('Indien', 'India', '印度', '印度', 'Inde', 'India', 'Asia/Kolkata'),
    'IS': ('Island', 'Iceland', '冰岛', '冰島', 'Islande', 'Islandia', 'Atlantic/Reykjavik'),
    'IT': ('Italien', 'Italy', '意大利', '義大利', 'Italie', 'Italia', 'Europe/Rome'),
    'JP': ('Japan', 'Japan', '日本', '日本', 'Japon', 'Japón', 'Asia/Tokyo'),
    'KR': ('Südkorea', 'South Korea', '韩国', '韓國', 'Corée du Sud', 'Corea del Sur', 'Asia/Seoul'),
    'LT': ('Litauen', 'Lithuania', '立陶宛', '立陶宛', 'Lituanie', 'Lituania', 'Europe/Vilnius'),
    'LU': ('Luxemburg', 'Luxembourg', '卢森堡', '盧森堡', 'Luxembourg', 'Luxemburgo', 'Europe/Luxembourg'),
    'LV': ('Lettland', 'Latvia', '拉脱维亚', '拉脫維亞', 'Lettonie', 'Letonia', 'Europe/Riga'),
    'MO': ('Macau', 'Macao', '中国澳门', '澳門', 'Macao', 'Macao', 'Asia/Macau'),
    'MX': ('Mexiko', 'Mexico', '墨西哥', '墨西哥', 'Mexique', 'México', 'America/Mexico_City'),
    'MY': ('Malaysia', 'Malaysia', '马来西亚', '馬來西亞', 'Malaisie', 'Malasia', 'Asia/Kuala_Lumpur'),
    'NL': ('Niederlande', 'Netherlands', '荷兰', '荷蘭', 'Pays-Bas', 'Países Bajos', 'Europe/Amsterdam'),
    'NO': ('Norwegen', 'Norway', '挪威', '挪威', 'Norvège', 'Noruega', 'Europe/Oslo'),
    'NZ': ('Neuseeland', 'New Zealand', '新西兰', '紐西蘭', 'Nouvelle-Zélande', 'Nueva Zelanda', 'Pacific/Auckland'),
    'PH': ('Philippinen', 'Philippines', '菲律宾', '菲律賓', 'Philippines', 'Filipinas', 'Asia/Manila'),
    'PL': ('Polen', 'Poland', '波兰', '波蘭', 'Pologne', 'Polonia', 'Europe/Warsaw'),
    'PT': ('Portugal', 'Portugal', '葡萄牙', '葡萄牙', 'Portugal', 'Portugal', 'Europe/Lisbon'),
    'RO': ('Rumänien', 'Romania', '罗马尼亚', '羅馬尼亞', 'Roumanie', 'Rumania', 'Europe/Bucharest'),
    'RS': ('Serbien', 'Serbia', '塞尔维亚', '塞爾維亞', 'Serbie', 'Serbia', 'Europe/Belgrade'),
    'SE': ('Schweden', 'Sweden', '瑞典', '瑞典', 'Suède', 'Suecia', 'Europe/Stockholm'),
    'SG': ('Singapur', 'Singapore', '新加坡', '新加坡', 'Singapour', 'Singapur', 'Asia/Singapore'),
    'SI': ('Slowenien', 'Slovenia', '斯洛文尼亚', '斯洛維尼亞', 'Slovénie', 'Eslovenia', 'Europe/Ljubljana'),
    'SK': ('Slowakei', 'Slovakia', '斯洛伐克', '斯洛伐克', 'Slovaquie', 'Eslovaquia', 'Europe/Bratislava'),
    'TH': ('Thailand', 'Thailand', '泰国', '泰國', 'Thaïlande', 'Tailandia', 'Asia/Bangkok'),
    'TR': ('Türkei', 'Türkiye', '土耳其', '土耳其', 'Turquie', 'Turquía', 'Europe/Istanbul'),
    'TW': ('Taiwan', 'Taiwan', '中国台湾', '臺灣', 'Taïwan', 'Taiwán', 'Asia/Taipei'),
    'UA': ('Ukraine', 'Ukraine', '乌克兰', '烏克蘭', 'Ukraine', 'Ucrania', 'Europe/Kyiv'),
    'AE': ('Vereinigte Arabische Emirate', 'United Arab Emirates', '阿联酋', '阿聯酋',
           'Émirats arabes unis', 'Emiratos Árabes Unidos', 'Asia/Dubai'),
    'US': ('Vereinigte Staaten', 'United States', '美国', '美國', 'États-Unis', 'Estados Unidos', 'America/New_York'),
    'VN': ('Vietnam', 'Vietnam', '越南', '越南', 'Viêt Nam', 'Vietnam', 'Asia/Ho_Chi_Minh'),
    'ZA': ('Südafrika', 'South Africa', '南非', '南非', 'Afrique du Sud', 'Sudáfrica', 'Africa/Johannesburg'),
}

# preselected country per panel language (the user changes it in one tap)
DEFAULT_FOR_LANG = {'de': 'DE', 'en': 'US', 'zh_hans': 'CN', 'zh_hant': 'TW', 'fr': 'FR', 'es': 'ES'}


def name(code, lang):
    return COUNTRIES[code][LANGS.index(lang)]


def item(code, lang):
    return '%s (%s)' % (name(code, lang), code)


def ordered(lang):
    """codes sorted by their name in `lang` (Chinese: by the English name, a stable and familiar order)"""
    key_lang = 'en' if lang.startswith('zh') else lang
    import unicodedata

    def key(code):
        n = unicodedata.normalize('NFKD', name(code, key_lang))
        return ''.join(c for c in n if not unicodedata.combining(c)).lower()
    return sorted(COUNTRIES, key=key)


# the most likely countries per panel language come first, then a divider, then all of them again
# (2026-11-09); the divider carries no code, so choosing it changes nothing
POPULAR = {               # five each: with the divider they fill the list page's first screen (six rows)
    'de': ('DE', 'AT', 'CH', 'US', 'GB'),
    'en': ('US', 'GB', 'CA', 'AU', 'DE'),
    'zh_hans': ('CN', 'HK', 'TW', 'SG', 'US'),
    'zh_hant': ('TW', 'HK', 'MO', 'CN', 'US'),
    'fr': ('FR', 'BE', 'CH', 'CA', 'DE'),
    'es': ('ES', 'MX', 'AR', 'US', 'DE'),
}
DIVIDER = '- - - - - - - - - - - - - - - -'


def entries(lang):
    """the dropdown in order: popular codes, None for the divider, then every code by name"""
    return list(POPULAR.get(lang, ())) + [None] + ordered(lang)


def dropdown_path(lang):
    """the panel's combobox list: items separated by \\r (TJC path syntax)"""
    return '\r'.join(DIVIDER if c is None else item(c, lang) for c in entries(lang))


def default_index(lang):
    return entries(lang).index(DEFAULT_FOR_LANG[lang])


def code_from_item(text):
    """'Deutschland (DE)' -> 'DE'; None if the text carries no known code"""
    text = (text or '').strip()
    if text.endswith(')') and '(' in text:
        code = text[text.rindex('(') + 1:-1].strip().upper()
        if code in COUNTRIES:
            return code
    return None


def zones_for(code, tab_paths=('/usr/share/zoneinfo/zone1970.tab', '/usr/share/zoneinfo/zone.tab')):
    """time zones of a country, default first. zone1970.tab lists several countries per line ("CH,DE,LI"), the
    zone's own country first. A zone of another country that only reaches this one through such a shared line
    (Germany got Europe/Zurich for Busingen next to Europe/Berlin, 2026-11-13: confusing) is left out
    when the country has zones of its own; a country without any (Liechtenstein: Zurich) keeps the shared ones."""
    zones, own = [], []
    for path in tab_paths:
        own, shared = [], []
        try:
            with open(path, encoding='utf-8') as f:
                for line in f:
                    if line.startswith('#') or not line.strip():
                        continue
                    parts = line.split('\t')
                    codes = parts[0].split(',')
                    if len(parts) >= 3 and code in codes:
                        z = parts[2].strip()
                        target = own if codes[0] == code else shared
                        if z not in own and z not in shared:
                            target.append(z)
        except OSError:
            continue
        zones = own or shared
        if zones:
            break
    default = COUNTRIES[code][-1] if code in COUNTRIES else None
    if default and not own:
        zones = []          # only zones of other countries (NL: Brussels): its own default zone says it better
    if default:
        if default in zones:
            zones.remove(default)
        zones.insert(0, default)
    return zones
