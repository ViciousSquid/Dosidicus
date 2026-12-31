"""German has every text, with the same places for names and numbers.

German lacked 493 of them - all the achievements among them - and showed
their keys instead.
"""
import importlib
import string
import unittest


def texts(language):
    return importlib.import_module(f'translations.{language}').translations


def places(text):
    return sorted((name, spec) for _before, name, spec, _conversion
                  in string.Formatter().parse(text) if name is not None)


class TranslationTests(unittest.TestCase):

    def test_german_has_every_text(self):
        self.assertEqual(sorted(set(texts('en')) - set(texts('de'))), [])

    def test_a_translation_fills_in_the_same_names_and_numbers(self):
        english = texts('en')
        for key, text in texts('de').items():
            if key in english and isinstance(text, str):
                with self.subTest(key=key):
                    self.assertEqual(places(text), places(english[key]))

    def test_a_squid_is_a_kalmar_in_german(self):
        self.assertEqual([key for key, text in texts('de').items()
                          if 'tintenfisch' in str(text).lower()], [])


if __name__ == '__main__':
    unittest.main()
