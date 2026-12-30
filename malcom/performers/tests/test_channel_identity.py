"""Tests for telling a performer's own channel from another act's (#176)."""

from django.test import SimpleTestCase

from performers.channel_identity import find_own_channel, is_performer_channel, shows_japan, title_names_performer


def _video(channel_name: str, channel_id: str, title: str = "Song") -> dict:
    return {"title": title, "channel_name": channel_name, "channel_id": channel_id}


class TestIsPerformerChannel(SimpleTestCase):
    def _check(self, expected: bool, pairs: tuple[tuple[str, str], ...]) -> None:  # noqa: FBT001
        for name, title in pairs:
            with self.subTest(name=name, title=title):
                self.assertEqual(is_performer_channel(name, title), expected)

    def test_title_is_the_name(self) -> None:
        self._check(
            True,
            (
                ("THE MAGNETS", "THE MAGNETS"),
                ("AKIARIM", "AKIARIM OFFICIAL CHANNEL"),
                ("バンド", "ばんど公式"),
                ("CAIKI", "CAIKI【公式】"),
                ("She Get Cheese", "She Get Cheese - Topic"),
                ("Dope Flamingo", "DopeFlamingoVEVO"),
                ("CHERRY NADE 169", "CHERRYNADE169"),
                ("サムライ・シバ・ロック", "サムライシバロック"),
                ("Radio Caroline", "Radio Caroline［official］"),
                ("BRIDEAR", "BRIDEARofficial"),
                ("BabyFaith", "BabyFaith JP"),
                ("KYANOS", "kyanos _JAPAN"),
                ("BAREBONES", "BAREBONES Tokyo"),
                ("MergingMoon", "MergingMoonTV"),
            ),
        )

    def test_title_has_the_name_and_another_reading_of_it(self) -> None:
        self._check(
            True,
            (
                ("暴動クラブ", "暴動クラブ Voodoo Club"),
                ("The Cheserasera", "The Cheserasera（ザ ケセラセラ）"),
                ("Tyrkouaz", "Tyrkouaz ティルクアーズ"),
                ("長久玲奈", "くれなちゃんねる【長久玲奈】"),
                ("リールー", "ハマサキトモヤ / リールー"),
                ("安達慶介", "安達慶介　赤い部屋"),
                ("BLANC PEARL", "BLANC PEARL~ブランパール~ official"),
                ("Inv.e.ga", "Inv.e.ga-インヴェガ-"),
            ),
        )

    def test_name_inside_a_longer_name_is_another_act(self) -> None:
        self._check(
            False,
            (
                ("LUCY", "LUCY ISLAND"),
                ("ルイ", "Lui ch. 鷹嶺ルイ - holoX -"),
                ("Nimbus", "Corona Nimbus"),
                ("tozama", "バンドTOZAMA"),
                ("With A Splash", "City Splash Festival"),
                ("The R.O.X & GWO", "The R.O.X"),
                ("CAL", "Vulf"),
                ("Timmy", "Timmy Trumpet"),
                ("Mimosa", "ayumi hamasaki"),
                ("NANONI", ""),
            ),
        )

    def test_empty_names_match_nothing(self) -> None:
        self._check(False, (("", "Some Channel"), ("LUCY", ""), ("LUCY", "Official Channel"), ("！！", "？？")))

    def test_name_made_of_a_common_word_still_matches_itself(self) -> None:
        self._check(True, (("LIVE", "LIVE"),))
        self._check(False, (("LIVE", "Music Channel"),))


class TestFindOwnChannel(SimpleTestCase):
    def test_single_channel_with_the_name(self) -> None:
        videos = [_video("Some Venue", "UC1"), _video("LUCY Official", "UC2"), _video("LUCY - Topic", "UC3")]
        self.assertEqual(find_own_channel("LUCY", videos), ("UC2", []))

    def test_topic_channel_when_there_is_no_other(self) -> None:
        self.assertEqual(find_own_channel("LUCY", [_video("LUCY - Topic", "UC3")]), ("UC3", []))

    def test_two_acts_with_the_name(self) -> None:
        for other in ("LUCY", "LUCY ISLAND"):
            with self.subTest(other=other):
                videos = [_video("Lucy", "UC1"), _video(other, "UC2")]
                self.assertEqual(find_own_channel("LUCY", videos), (None, ["Lucy", other]))

    def test_no_channel_with_the_name(self) -> None:
        self.assertEqual(find_own_channel("LUCY", [_video("Some Venue", "UC1"), _video("", "UC2")]), (None, []))


class TestTitleNamesPerformer(SimpleTestCase):
    def test_title_starts_with_the_name(self) -> None:
        for name, title in (
            ("RAN", "RAN - Official MV"),
            ("Hold me tight", "[Hold me tight] Official MV"),
            ("JasonAndrew", "JasonAndrew 04/05/2026"),
            ("IRIS MONDO", "IRIS MONDO live in Korea"),
            ("バイリンジボーイ", "バイリンジボーイ/ グッバイガール"),
        ):
            with self.subTest(title=title):
                self.assertTrue(title_names_performer(name, title))

    def test_title_of_another_act(self) -> None:
        for name, title in (
            ("KEN", "Ken Carson - LIVE @ Beach, Please!"),
            ("RAN", "Rancid - Time Bomb"),
            ("Hold me tight", "BTS (방탄소년단) - 잡아줘 (Hold Me Tight)  Live Concert in Japan"),
            ("Dope Flamingo", "BTS (방탄소년단) 'DOPE' (쩔어) Love Yourself : Speak Youself [Live Video ]"),
            ("GORILLA SNOC", "Bruno Mars - Gorilla (Live at iHeartRadio Music Festival 2013)"),
            ("Nimbus", "Nimbus Sextet - Live at New Morning"),
            ("", "Song"),
        ):
            with self.subTest(title=title):
                self.assertFalse(title_names_performer(name, title))


class TestShowsJapan(SimpleTestCase):
    def test_country_decides_when_it_is_set(self) -> None:
        self.assertTrue(shows_japan("JP", "LUCY"))
        self.assertFalse(shows_japan("KR", "LUCY", "일본 ライブ Tokyo"))

    def test_japanese_text_or_place_without_a_country(self) -> None:
        self.assertTrue(shows_japan("", "Mitei", "優しいあなたを、優しい唄で。"))
        self.assertTrue(shows_japan("", "wombscape", "an art-core group based in Tokyo Japan"))

    def test_no_sign(self) -> None:
        self.assertFalse(shows_japan("", "Midline", "a 4-piece indie hard rock band"))
        self.assertFalse(shows_japan("", "LUCY", "밴드 루시"))
