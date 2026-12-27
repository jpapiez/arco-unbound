# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""The display language for the web interfaces (mixin for ownpanel.OwnScreen): the language chosen in the display's
setup or settings is also set in Mainsail and Fluidd (2026-11-24). Both keep their interface settings in
Moonraker's database and read them when the page loads, so a change shows after a reload of the web page.

A language the owner picked in Mainsail or Fluidd is left alone: the value is written only while the web
interface has none of its own (no entry; Fluidd also "default" = follow the browser) or still holds the one this
display wrote last (settings key webui_lang, per interface). Changing the language in the web interface therefore
ends the following for that interface; the display never takes a language back from it.
"""
import logging

log = logging.getLogger('arcoscreen.ownwebui')

# display language (countries.LANGS) -> the interface's own code. Both ship all six (Mainsail v2.20 locales/*.json,
# Fluidd v1.39 locales/*.yaml); Traditional Chinese in Fluidd is zh-HK: its new zh-TW has hardly any texts yet. A
# language missing here becomes English.
WEBUI_LANGS = {
    'mainsail': ('general.language', {'de': 'de', 'en': 'en', 'zh_hans': 'zh', 'zh_hant': 'zh_TW',
                                      'fr': 'fr', 'es': 'es'}),
    'fluidd': ('uiSettings.general.locale', {'de': 'de', 'en': 'en', 'zh_hans': 'zh-CN', 'zh_hant': 'zh-HK',
                                             'fr': 'fr', 'es': 'es'}),
}
UNSET = (None, '', 'default')                   # no language of its own (Fluidd: "default" = the browser's)


class WebUiLangMixin:
    async def webui_lang_sync(self):
        """set the display's language in Mainsail and Fluidd where the owner has not chosen one there"""
        lang = self.lang
        written = dict(self.settings.get('webui_lang') or {})
        changed = False
        for ui, (key, codes) in WEBUI_LANGS.items():
            want = codes.get(lang) or codes['en']        # a language the interface does not have
            try:
                now = await self.webui_get(ui, key)
            except Exception as e:                   # Moonraker not reachable: next time
                log.warning('%s language: %s', ui, e)
                continue
            if now == want:
                if written.get(ui) != want:
                    written[ui], changed = want, True
                continue
            if now not in UNSET and now != written.get(ui):
                log.info('%s language %r was chosen there - left alone', ui, now)
                continue
            try:
                await self.mr.call('server.database.post_item', {'namespace': ui, 'key': key, 'value': want})
            except Exception as e:
                log.warning('%s language: %s', ui, e)
                continue
            log.info('%s language %r -> %r (display: %s)', ui, now, want, lang)
            written[ui], changed = want, True
        if changed:
            self.settings.set('webui_lang', written)

    async def webui_get(self, ui, key):
        """the stored value, None when the namespace or the key does not exist (Moonraker answers 404 then)"""
        try:
            res = await self.mr.call('server.database.get_item', {'namespace': ui, 'key': key})
        except Exception as e:
            if '404' in str(e) or 'not found' in str(e).lower():
                return None
            raise
        return (res or {}).get('value')
