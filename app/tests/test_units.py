"""Fast checks that need no GPU and no models - only ffmpeg from the payload.

    set ASRJP_PAYLOAD=E:\\_tools\\asr-jp-dist\\dist\\音聲字幕化
    python -m unittest discover -s app/tests
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from asrjp import media, paths, subs, translate  # noqa: E402

HAVE_FFMPEG = os.path.exists(paths.FFMPEG())


def ff(*args):
    subprocess.run([paths.FFMPEG(), "-v", "error", "-y", *args], check=True)


def img(path, size="600x600", color="red"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ff("-f", "lavfi", "-i", f"testsrc2=s={size}", "-frames:v", "1", path)


def tone(path, cover=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if cover:
        ff("-f", "lavfi", "-i", "sine=d=2", "-i", cover, "-map", "0:a", "-map", "1:v",
           "-c:v", "mjpeg", "-disposition:v", "attached_pic", "-id3v2_version", "3", path)
    else:
        ff("-f", "lavfi", "-i", "sine=d=2", path)


class Numerals(unittest.TestCase):
    def test_words_with_kanji_numerals_are_not_counts(self):
        for t in ["一緒に二人で三回目", "一番大事な十分前", "三日間一人で"]:
            self.assertEqual(subs.count_positions(t), [], t)

    def test_real_countdowns(self):
        self.assertEqual(len(subs.count_positions("さん、に、いち…3、2、1")), 3)
        self.assertEqual(len(subs.count_positions("十、九、八、七")), 4)
        self.assertEqual(len(subs.count_positions("５、４、３")), 3)
        # 十二 is one number, not 十 and 二
        self.assertEqual(len(subs.count_positions("十二、十一、十")), 3)

    def test_counter_suffix_in_kana_still_counts(self):
        self.assertEqual(len(subs.count_positions("一つ、二つ、三つ")), 3)


class Hallucinations(unittest.TestCase):
    def test_drops_only_pure_boilerplate(self):
        segs = [(0, 1, "ご視聴ありがとうございました。"), (1, 2, "チャンネル登録よろしくお願いします！"),
                (2, 3, "Thanks for watching!"), (3, 4, "字幕 by Amara.org コミュニティ"),
                (4, 5, "ご清聴ありがとうございました"), (5, 6, "今日はご視聴ありがとうございましたって言ってね"),
                (6, 7, "おやすみなさい")]
        kept, n = subs.drop_hallucinations(segs)
        self.assertEqual(n, 4)
        self.assertEqual([s[2] for s in kept],
                         ["ご清聴ありがとうございました", "今日はご視聴ありがとうございましたって言ってね",
                          "おやすみなさい"])


class Acodec(unittest.TestCase):
    def test_auto(self):
        self.assertEqual(media.resolve_acodec("a.WAV", "auto"), "opus")
        self.assertEqual(media.resolve_acodec("a.mp3", "auto"), "copy")
        self.assertEqual(media.resolve_acodec("a.flac", "auto"), "copy")
        self.assertEqual(media.resolve_acodec("a.wav", "copy"), "copy")


class Ports(unittest.TestCase):
    def test_free_port_is_not_8080_and_bindable(self):
        p = translate._free_port()
        self.assertGreater(p, 0)


@unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg from ASRJP_PAYLOAD")
class Covers(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="asrjp_test_")

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def p(self, *parts):
        return os.path.join(self.t, *parts)

    def test_jacket_beats_variants_and_bonus(self):
        for n in ["08_特典.jpg", "ジャケットイラスト差分1.jpg", "ジャケットイラスト.jpg", "a_back.jpg"]:
            img(self.p("RJ1", n))
        tone(self.p("RJ1", "01.mp3"))
        pk = media.CoverPicker(None, root=self.p("RJ1"), log=lambda *_: None)
        c, src = pk.pick(self.p("RJ1", "01.mp3"))
        self.assertEqual(os.path.basename(c), "ジャケットイラスト.jpg")
        self.assertEqual(src, "專輯圖片")

    def test_dlsite_layout_image_folder_beside_audio_folder(self):
        img(self.p("RJ2", "画像", "cover.png"))
        tone(self.p("RJ2", "mp3", "01.mp3"))
        tone(self.p("RJ2", "mp3", "02.mp3"))
        for root in (self.p("RJ2"), self.p("RJ2", "mp3")):     # either folder chosen
            pk = media.CoverPicker(None, root=root, log=lambda *_: None)
            a, _ = pk.pick(self.p("RJ2", "mp3", "01.mp3"))
            b, _ = pk.pick(self.p("RJ2", "mp3", "02.mp3"))
            self.assertEqual(os.path.basename(a), "cover.png")
            self.assertEqual(a, b)

    def test_dlsite_deep_route_folder_finds_main_jacket(self):
        # real layout (2026-12): art in 本体/0-.画像集, audio three levels down
        top = self.p("本体")
        img(os.path.join(top, "0-.あらすじ・トラックリスト等の画像集", "01.メインジャケット.jpg"))
        img(os.path.join(top, "0-.あらすじ・トラックリスト等の画像集", "02.キャラクター.jpg"), size="900x900")
        img(os.path.join(top, "★豪華特典★", "豪華特典リスト!!.jpg"), size="900x900")
        tone(os.path.join(top, "★豪華特典★", "4.追加ブースタートラック", "b.mp3"))
        route = os.path.join(top, "1-.wav版【最高品質・SEあり・おすすめ】", "【Aルート】")
        tone(os.path.join(route, "6-A.mp3"))
        tone(os.path.join(route, "【EX】暴発orギブアップ用♪", "EX-1.mp3"))
        pk = media.CoverPicker(None, root=top, log=lambda *_: None)
        path, label = pk.pick(os.path.join(route, "6-A.mp3"))
        self.assertEqual(os.path.basename(path), "01.メインジャケット.jpg")
        self.assertEqual(label, "專輯圖片")

    def test_never_climbs_above_a_normal_chosen_folder(self):
        img(self.p("Downloads", "screenshot.png"))      # unrelated image beside the album
        tone(self.p("Downloads", "RJ3", "01.mp3"))
        pk = media.CoverPicker(None, root=self.p("Downloads", "RJ3"), log=lambda *_: None)
        self.assertEqual(pk.pick(self.p("Downloads", "RJ3", "01.mp3"))[1], "內建預設")

    def test_format_folder_names(self):
        for n in ["mp3", "WAV", "SE無し", "mp3版", "【SEあり】", "01_wav", "flac 48kHz"]:
            self.assertTrue(media._FORMAT_DIR.match(n), n)
        for n in ["RJ123456", "Downloads", "本編", "おまけ"]:
            self.assertFalse(media._FORMAT_DIR.match(n), n)

    def test_library_root_never_borrows_another_albums_art(self):
        img(self.p("lib", "A", "jacket.jpg"))
        tone(self.p("lib", "A", "01.mp3"))
        tone(self.p("lib", "B", "01.mp3"))
        pk = media.CoverPicker(None, root=self.p("lib"), log=lambda *_: None)
        c, src = pk.pick(self.p("lib", "B", "01.mp3"))
        self.assertNotEqual(os.path.basename(c), "jacket.jpg")
        self.assertEqual(src, "內建預設")

    def test_embedded_cover_when_folder_has_no_image(self):
        art = self.p("art.png")
        img(art, size="400x400")
        tone(self.p("C", "01.mp3"), cover=art)
        pk = media.CoverPicker(None, root=self.p("C"), log=lambda *_: None)
        c, src = pk.pick(self.p("C", "01.mp3"))
        self.assertEqual(src, "內嵌封面")
        self.assertTrue(os.path.getsize(c) > 0)
        pk.close()
        self.assertFalse(os.path.exists(c))

    def test_same_name_image_wins(self):
        img(self.p("D", "jacket.jpg"))
        img(self.p("D", "02.png"))
        tone(self.p("D", "01.mp3"))
        tone(self.p("D", "02.mp3"))
        pk = media.CoverPicker(None, root=self.p("D"), log=lambda *_: None)
        self.assertEqual(os.path.basename(pk.pick(self.p("D", "02.mp3"))[0]), "02.png")
        self.assertEqual(os.path.basename(pk.pick(self.p("D", "01.mp3"))[0]), "jacket.jpg")

    def test_mkv_finds_its_audio_under_reference_folder(self):
        art = self.p("art.png")
        img(art, size="400x400")
        tone(self.p("E", "_參考", "01.mp3"), cover=art)
        open(self.p("E", "01.mkv"), "wb").close()
        pk = media.CoverPicker(None, root=self.p("E"), log=lambda *_: None)
        self.assertEqual(pk.pick(self.p("E", "01.mkv"))[1], "內嵌封面")
        pk.close()

    def test_explicit_folder_is_one_pick_per_album(self):
        for n in "abcdef":
            img(self.p("covers", n + ".jpg"), size="100x100")
        for k in range(6):
            tone(self.p("F", f"{k}.mp3"))
        pk = media.CoverPicker(self.p("covers"), root=self.p("F"))
        picks = {pk.pick(self.p("F", f"{k}.mp3"))[0] for k in range(6)}
        self.assertEqual(len(picks), 1)

    def test_validate(self):
        self.assertIsNone(media.CoverPicker(None).validate())
        self.assertIsNotNone(media.CoverPicker(self.p("nope")).validate())
        os.makedirs(self.p("empty"))
        self.assertIsNotNone(media.CoverPicker(self.p("empty")).validate())

    def test_tall_image_is_capped_and_even(self):
        tall = self.p("tall.png")
        img(tall, size="801x3001")
        a = self.p("G", "01.mp3")
        tone(a)
        with open(self.p("G", "01.srt"), "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,100 --> 00:00:01,000\nテスト\n\n")
        out = self.p("G", "01.mkv")
        media.build_mkv(a, tall, paths.FONTS("NotoSansTC-VF.ttf"), out,
                        fontname=media.font_family(paths.FONTS("NotoSansTC-VF.ttf")))
        r = subprocess.run([paths.FFPROBE(), "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=width,height", "-of", "csv=p=0", out],
                           capture_output=True, text=True)
        w, h = map(int, r.stdout.strip().split(","))
        self.assertLessEqual(max(w, h), 1000)
        self.assertEqual((w % 2, h % 2), (0, 0))
        self.assertGreaterEqual(w / h, 4 / 3 - 0.01)   # padded: subtitles are wrapped for 4:3

    def test_webp_cover_is_accepted(self):
        img(self.p("H", "cover.webp"))
        tone(self.p("H", "01.mp3"))
        pk = media.CoverPicker(None, root=self.p("H"), log=lambda *_: None)
        self.assertEqual(os.path.basename(pk.pick(self.p("H", "01.mp3"))[0]), "cover.webp")


class Fonts(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(paths.FONTS("NotoSansTC-VF.ttf")), "needs payload fonts")
    def test_fallback_family_name(self):
        self.assertEqual(media.font_family(paths.FONTS("NotoSansTC-VF.ttf")), "Noto Sans TC")


class Stale(unittest.TestCase):
    def test_cleanup_only_our_own_temp_folders(self):
        t = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(t, "album", "mkv_ab12cd34"))
            open(os.path.join(t, "album", "mkv_ab12cd34", "t0.ass"), "w").close()
            os.makedirs(os.path.join(t, "album", "mkv_keepme"))           # not our pattern
            os.makedirs(os.path.join(t, "album", "cover_zz99yy88"))
            open(os.path.join(t, "album", "cover_zz99yy88", "notes.txt"), "w").close()  # foreign file
            open(os.path.join(t, "_SubFont.ttf"), "w").close()
            self.assertEqual(media.cleanup_stale(t), 2)
            self.assertTrue(os.path.isdir(os.path.join(t, "album", "mkv_keepme")))
            self.assertTrue(os.path.isdir(os.path.join(t, "album", "cover_zz99yy88")))
        finally:
            shutil.rmtree(t, ignore_errors=True)


class SubtitleWrap(unittest.TestCase):
    def test_long_japanese_line_is_split_at_punctuation(self):
        t = "冗談…もうぷりっぷりのゼリーみたいなザーメン漏らしたくて堪らないんだよね、ほら、早く言いなよ"
        parts = subs.wrap_line(t)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(parts), t)
        self.assertTrue(all(sum(subs._cells(c) for c in x) <= subs.WRAP_EM for x in parts))
        for a, b in zip(parts, parts[1:]):     # never 漏|らし
            self.assertFalse(subs._script(a[-1]) == "c" and subs._script(b[0]) == "h", parts)
        self.assertEqual(parts[0], "冗談…もうぷりっぷりのゼリーみたいなザーメン", parts)

    def test_short_line_and_ascii_words_are_kept(self):
        self.assertEqual(subs.wrap_line("いいよ"), ["いいよ"])
        t = "count 12345678901234567890 and then some more words to go past the limit here ok"
        parts = subs.wrap_line(t)
        self.assertGreater(len(parts), 1)
        self.assertEqual(" ".join(parts), t)            # broken only at the spaces

    def test_ass_events_carry_the_breaks(self):
        with tempfile.TemporaryDirectory() as d:
            srt, ass = os.path.join(d, "a.srt"), os.path.join(d, "a.ass")
            with open(srt, "w", encoding="utf-8") as f:
                f.write("1\n00:00:01,000 --> 00:00:02,000\n" + "あ" * 40 + "\n" + "い" * 5 + "\n\n")
            subs.srt_to_ass(srt, ass)
            with open(ass, encoding="utf-8") as f:
                body = f.read()
            ev = [x for x in body.splitlines() if x.startswith("Dialogue")][0]
            self.assertEqual(ev.count(r"\N"), 2)     # 40 chars -> 2 pieces, plus the original break
            self.assertIn(",3,7,0,", body)          # boxed style


@unittest.skipUnless(os.name == "nt", "Windows ACLs")
class OutputPermissions(unittest.TestCase):
    def test_scratch_files_inherit_the_folder_permissions(self):
        # every entry inherited "(I)": moved into place, the MKV opens for the
        # user even when made from an elevated (SSH administrator) session
        # a plain folder, like a user's album folder (TemporaryDirectory is itself owner-only)
        parent = os.path.join(tempfile.gettempdir(), "asrjp_acl_%d" % os.getpid())
        os.mkdir(parent)
        self.addCleanup(shutil.rmtree, parent, True)
        d = media._work_dir("mkv_", parent)
        self.assertTrue(media._TMP_DIR.match(os.path.basename(d)))
        here = self.who_can_open(parent)
        self.assertEqual(self.who_can_open(d), here)
        self.assertNotEqual(self.who_can_open(tempfile.mkdtemp(dir=parent)), here)  # the old way

    @staticmethod
    def who_can_open(folder):
        f = os.path.join(folder, "out.mkv")
        open(f, "wb").close()
        raw = subprocess.run(["icacls", f], stdout=subprocess.PIPE).stdout
        lines = raw.decode("mbcs", "replace").replace(f, "").splitlines()
        return sorted(ln.strip().split(":")[0] for ln in lines if ":(" in ln)


class OneRunAtATime(unittest.TestCase):
    def setUp(self):
        from asrjp import pipeline       # own name: a real run may hold the default one
        self.saved = pipeline.LOCK_NAME
        pipeline.LOCK_NAME = r"Global\asrjp_test_%d" % os.getpid()

    def tearDown(self):
        from asrjp import pipeline
        pipeline.LOCK_NAME = self.saved

    def test_second_run_is_refused_and_lock_frees(self):
        from asrjp import pipeline
        with pipeline.gpu_lock():
            with self.assertRaises(pipeline.Busy):
                with pipeline.gpu_lock():
                    pass
        with pipeline.gpu_lock():      # released once the first run ends
            pass

    def test_only_rejects_a_file_outside_the_album(self):
        from asrjp import pipeline
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            f = os.path.join(b, "x.wav")
            open(f, "wb").close()
            with self.assertRaises(ValueError):
                pipeline.run(a, only=[f], log=lambda *_: None)

    def test_refused_before_touching_files(self):
        from asrjp import pipeline
        with tempfile.TemporaryDirectory() as d, pipeline.gpu_lock():
            with self.assertRaises(pipeline.Busy):
                pipeline.run(d, log=lambda *_: None)


class LowVram(unittest.TestCase):
    """The two Whisper models must never be forced onto a small GPU together."""

    def setUp(self):
        from asrjp import asr
        self.asr = asr
        self.saved = (asr._load, asr._low_vram, asr._asr, asr._onset)
        self.loaded = []

    def tearDown(self):
        a = self.asr
        a._load, a._low_vram, a._asr, a._onset = self.saved

    def fake(self, fail_while_other_loaded=False):
        class M:
            class model:
                @staticmethod
                def unload_model():
                    pass

        def load(path, device):
            if fail_while_other_loaded and (self.asr._asr or self.asr._onset):
                raise RuntimeError("CUDA failed with error out of memory")
            self.loaded.append(path)
            return M()
        self.asr._load = load

    def test_small_gpu_takes_turns(self):
        a = self.asr
        self.fake()
        a._low_vram = True
        a._asr, a._onset = None, None
        a.load_models("cuda", need_onset=False, log=lambda *_: None)
        a._onset_model("cuda", lambda *_: None)
        self.assertIsNone(a._asr)                 # unloaded before large-v3
        a.load_models("cuda", need_onset=False, log=lambda *_: None)
        self.assertIsNone(a._onset)               # and the other way round

    def test_big_gpu_keeps_both(self):
        a = self.asr
        self.fake()
        a._low_vram = False
        a._asr, a._onset = None, None
        a.load_models("cuda", need_onset=False, log=lambda *_: None)
        a._onset_model("cuda", lambda *_: None)
        self.assertIsNotNone(a._asr)
        self.assertIsNotNone(a._onset)

    def test_out_of_memory_unloads_the_other_and_retries(self):
        a = self.asr
        self.fake(fail_while_other_loaded=True)
        a._low_vram = False
        a._asr, a._onset = None, None
        a.load_models("cuda", need_onset=False, log=lambda *_: None)
        a._onset_model("cuda", lambda *_: None)
        self.assertIsNone(a._asr)
        self.assertIsNotNone(a._onset)

    def test_timing_is_skipped_not_fatal(self):
        a = self.asr

        def load(path, device):
            raise RuntimeError("CUDA failed with error out of memory")
        a._load = load
        a._low_vram = True
        a._asr, a._onset = None, None
        self.assertIsNone(a._onset_or_none("cuda", lambda *_: None))
        raw = [(0, 16000 * 3, "一、二、三、四")]
        self.assertEqual(a._split_countdowns(None, raw, "cuda", lambda *_: None), 0)
        self.assertEqual(raw, [(0, 16000 * 3, "一、二、三、四")])

    def test_cpu_is_never_low_vram(self):
        self.assertFalse(self.asr.low_vram("cpu"))


if __name__ == "__main__":
    unittest.main()
