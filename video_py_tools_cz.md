# Video Python tools

Tahle složka obsahuje jednoduché pomocné nástroje pro práci s videem přes Python a FFmpeg.

## Základní uspořádání

- Vstupní videa se běžně dávají do `./src`.
- Výstupy se běžně ukládají do `./new`.
- Vygenerované náhledy se mohou ukládat také do `./new_thumb`, pokud se tak nastaví přes příkaz nebo konfiguraci.
- Místní FFmpeg je součástí projektu:

```text
tools/ffmpeg-npm/node_modules/@ffmpeg-installer/win32-x64/ffmpeg.exe
```

Nástroje jsou připravené na běžnou práci s „podivnými“ názvy souborů: mezery, diakritika, apostrofy, pomlčky, různé symboly nebo emoji v názvu videa. Cesty se předávají FFmpegu jako samostatné argumenty, ne jako ručně slepený příkazový text, takže názvy typu `Step Into the Magic of Venice’s Secret Festival! - AI Short Film.mp4` nebo `xBeyond the Black Mirrors ✨ A Steampunk Fairytale.mp4` jsou v pořádku.

## video_analyze.py

`video_analyze.py` projde soubory ve složce `src` a vytvoří textový přehled do `report.txt`.

Typické použití:

```powershell
python video_analyze.py
```

Co dělá:

- bere všechny soubory ze `src`, včetně souborů v podsložkách;
- zapisuje jeden společný report do `report.txt`;
- u každého souboru vypíše název, příponu, odhad typu podle přípony, velikost a čas poslední změny;
- přidá otisk souboru: u menších souborů plný `sha256`, u velkých rychlý otisk ze začátku a konce souboru;
- vypíše prvních 32 bajtů souboru jako hex/ascii hlavičku;
- ve výchozím režimu nepouští `ffprobe`, protože může na některých souborech padat;
- bez `ffprobe` zkusí vlastním parserem přečíst základní metadata MP4 nebo AVI, například kontejner, boxy, streamy, kodek, rozlišení, délku, FPS nebo audio parametry;
- pokud složka `src` neexistuje nebo je prázdná, zapíše tuto informaci do `report.txt`.

Volitelné zapnutí `ffprobe`:

```powershell
$env:ANALYZE_USE_FFPROBE = "1"
python video_analyze.py
```

Když je `ANALYZE_USE_FFPROBE=1`, nástroj se pokusí použít `ffprobe` z `PATH` a doplnit podrobnější metadata kontejneru, streamů a kapitol. Pokud `ffprobe` není dostupný nebo selže, report zapíše chybu a pokračuje fallback analýzou.

## video_splitter.py

`video_splitter.py` dělí videa na přibližně stejné části podle `video_splitter.json`.

Typické použití:

```powershell
python video_splitter.py
```

Kontrola bez vytváření videí:

```powershell
python video_splitter.py --dry-run
```

Co dělá:

- bere videa ze `source_dir`, výchozí `src`;
- ukládá části do `output_dir`, výchozí `new`;
- výchozí počet částí je `2`;
- výstupy pojmenuje jako původní název plus `_01`, `_02`, např. `film_01.mp4`, `film_02.mp4`;
- při 3 a více částech použije stejné číslování, např. `_01`, `_02`, `_03`;
- řeže bez rekomprese přes `-c copy`, takže je rychlý;
- řez může být mírně nepřesný, protože FFmpeg může použít nejbližší keyframe;
- umí filtrovat přípony videí;
- přes `input_files` lze omezit běh jen na konkrétní soubory;
- zapisuje nejdřív do `output_dir/_tmp/*.partial.mp4` a finální soubor vytvoří až po ověření;
- u MP4 výstupů kontroluje, že nechybí `moov` metadata, aby po přerušení nezůstal rozbitý soubor jako hotový.

## video_splitter.json

Aktuální soubor `video_splitter.json`:

```json
{
  "source_dir": "src_split",
  "output_dir": "new_split",
  "parts": 3,
  "overwrite": false,
  "ffmpeg": "tools/ffmpeg-npm/node_modules/@ffmpeg-installer/win32-x64/ffmpeg.exe",
  "input_files": [],
  "video_extensions": [
    ".mp4",
    ".mov",
    ".m4v",
    ".mkv",
    ".avi",
    ".webm",
    ".wmv"
  ]
}
```

Nejdůležitější položky:

- `parts`: na kolik částí se video rozdělí, například `2`, `3`, `4`;
- `overwrite`: `false` znamená nepřepisovat hotové výstupy;
- `input_files`: prázdné pole znamená zpracovat všechna videa ve `source_dir`; pokud se vyplní, zpracují se jen uvedené soubory;
- `video_extensions`: přípony, které se mají považovat za video.

## video_transform.py

`video_transform.py` převádí vstupní videa ze `src` do výstupní složky `new` podle nastavení ve `video_transform.json` nebo v jiném předaném JSON souboru.

Typické použití:

```powershell
python video_transform.py
```

Co dělá:

- bere jen soubory, které začínají prefixem z nastavení, výchozí prefix je `x`;
- výstup pojmenuje bez tohoto prefixu, např. `src/xMoje video.mp4` uloží jako `new/Moje video.mp4`;
- převádí video přes FFmpeg na nastavené video/audio/container parametry;
- výchozí výstupní přípona je `.mp4`;
- umí ukazovat průběh převodu;
- před převodem dělá krátký self-test FFmpeg;
- používá dočasnou složku `new/_tmp`;
- kontroluje, jestli je na výstupním disku rozumné množství volného místa;
- před převodem umí odhalit nečitelné MP4 bez `moov` metadat;
- pokud cílový soubor existuje a `overwrite` je `false`, soubor přeskočí.

Užitečné volby:

```powershell
python video_transform.py --dry-run
python video_transform.py --self-test-only
python video_transform.py setup2.json
```

Konfigurace je hlavně ve `video_transform.json`:

- `source_dir`: vstupní složka, výchozí `src`;
- `output_dir`: výstupní složka, výchozí `new`;
- `input_prefix`: prefix vstupních souborů, výchozí `x`;
- `output_extension`: výstupní přípona, výchozí `.mp4`;
- `overwrite`: jestli přepisovat existující výstupy;
- `ffmpeg`: cesta k FFmpeg;
- `video`: kodek, preset, CRF, pixel format, profil a extra argumenty;
- `audio`: kodek, bitrate, kanály, sample rate a extra argumenty;
- `container`: např. `movflags` a extra argumenty.

Aktuální `video_transform.json` používá `input_prefix` nastavený na `y`, výstupní příponu `.mp4`, video `libx264` s `crf 26`, preset `fast`, profil `high`, audio `aac` 128k a `+faststart`.

`setup2.json` je alternativní nastavení s jiným CRF/profilem a parametry x264.

## video_thumb.py

`video_thumb.py` vytváří obrázkové náhledy videí jako PNG kontaktní list 3x3.

Pixelový font pro titulky a časové popisky je vytažený do `lib/pixel_font.py`, aby se dal používat i z dalších nástrojů.

Ukázkové použití fontu je v `test_pixel_font.py`; vytvoří 320x240 PNG náhled do `new_thumb/pixel_font_demo.png`.

Typické použití:

```powershell
python video_thumb.py
```

Co dělá:

- najde videa ve vstupní složce;
- z každého videa vybere 9 časů rozložených přes délku videa;
- z těchto míst vytáhne snímky přes FFmpeg;
- složí je do jednoho PNG obrázku 3x3;
- může dokreslit časové popisky `HH:MM:SS`;
- může dokreslit horní pruh s názvem zdrojového souboru;
- umí rychlé seekování na keyframech, případně přesnější ale pomalejší seekování přes volbu `--accurate`.

Užitečné volby:

```powershell
python video_thumb.py --output-dir new_thumb
python video_thumb.py --size 480:270
python video_thumb.py --no-label
python video_thumb.py --no-title
python video_thumb.py --overwrite
python video_thumb.py --accurate
```

## video_thumb.json

Samostatný `video_thumb.json` tu zatím není. Aktuální `video_thumb.py` bere výchozí nastavení z `video_transform.json` a dá se přepnout přes volbu `--setup`:

```powershell
python video_thumb.py --setup video_transform.json
```

Pro náhledy se z `video_transform.json` prakticky používá hlavně:

- `source_dir`: odkud brát vstupní videa;
- `output_dir`: kam ukládat PNG výstupy;
- `ffmpeg`: cesta k místnímu FFmpeg.

Pokud bude později potřeba oddělit konfiguraci náhledů od převodu videí, dává smysl přidat samostatný `video_thumb.json` a pouštět:

```powershell
python video_thumb.py --setup video_thumb.json
```

Příklad budoucího `video_thumb.json`:

```json
{
  "source_dir": "src",
  "output_dir": "new_thumb",
  "ffmpeg": "tools/ffmpeg-npm/node_modules/@ffmpeg-installer/win32-x64/ffmpeg.exe"
}
```
