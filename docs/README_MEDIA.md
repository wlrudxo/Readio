# Readio Studio demo

The [story](../samples/too-many-detectives/README.md) is CC0 1.0. All three voices are synthetic. [Irodori v5 Small RF40](https://huggingface.co/Aratako/Irodori-TTS-v5-Small#license--ethical-restrictions) supports [voice captions](https://github.com/Aratako/Irodori-TTS/blob/2cb61fbec0594815809cb59ed01487b1c7157060/README.md#quick-start). The model is MIT-licensed and the model card prohibits impersonation, cloning without consent and deceptive use. We generated the references from text alone, without human recordings or SilentCipher.

## Make the voices

Follow the [Windows setup](../README.md#install-irodori-and-download-models). Set `$iro` to the external Irodori checkout. In PowerShell, start in the repository root with shared FFmpeg on PATH. Use an empty demo folder and a separate Electron profile.

```powershell
$demo = "$PWD/.test-runs/demo"
$env:AI_AUDIOBOOK_DATA_DIR = "$demo/data"
$env:LOCALAPPDATA = "$demo/local"
$env:AI_AUDIOBOOK_TTS_WORK_DIR = "$demo/tts_jobs"
$env:TEMP = $env:TMP = "$demo/tmp"
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
backend/.venv/Scripts/python.exe samples/too-many-detectives/build_epub.py
$rf, $codec = & "$iro/.venv/Scripts/python.exe" -c "from backend.scripts.model_downloads import resolve_model_files; print(*resolve_model_files('Aratako/Irodori-TTS-v5-Small'), sep=chr(10))"
$common = @('--checkpoint', $rf, '--codec-repo', $codec, '--num-steps', '40', '--text', '探偵がひとりなら、事件は解決する。探偵がふたりなら、事件は議論になる。')
& "$iro/.venv/Scripts/python.exe" "$iro/infer.py" @common --seed 517 --voice-caption '大人の女性の中低音の声。温かい響きで、なめらかに澄んでいる。' --style-caption '物語を穏やかに朗読する。自然な間を取り、言葉をはっきりと読む。' --output-wav "$demo/narrator.wav"
& "$iro/.venv/Scripts/python.exe" "$iro/infer.py" @common --seed 208 --voice-caption '落ち着いた低めの声の男性。張りがあり、なめらかな声質。' --style-caption '少し得意げに、淡々と話す。落ち着いたテンポで歯切れよく。' --output-wav "$demo/kengo.wav"
& "$iro/.venv/Scripts/python.exe" "$iro/infer.py" @common --seed 208 --voice-caption '若い女性の中音の声。張りのある、なめらかで明るい声質。' --style-caption '友達に話しかけるように、表情豊かに話す。明るく自然な抑揚をつける。' --output-wav "$demo/hibiki.wav"
```

## Record the scene

Import the EPUB and the three WAVs into the isolated Studio library. In chapter 1, start at 「ケンゴは、辞書を閉じないまま言った。」 Assign the narrator to segments 166 and 171, Kengo to 167 and 169, and Hibiki to 168 and 170. Generate 166–171 with RF40, BF16, one worker and seed base 1234. The demo library uses silence outside this scene. The public EPUB builder substitutes placeholders for the artwork.

Enable **문장 선택** and **재생 문장 따라가기**. Set the text size to 122%. Record the library, open the book and play from 166. We captured Electron offscreen paint events at 1280 × 800 and sampled the latest frame every 40 ms. We cut 1.52 seconds while opening the book and held the last highlighted sentence through the end of the clip. Save the frames as a 25 fps silent video. For each segment, subtract the player's local audio time from the elapsed capture time and adjust for any cuts. The offsets below are milliseconds for this take. Use the six generated WAVs in order.

```powershell
$inputs = @()
$mix = ''
$offsets = 2772,6352,13412,16232,18812,21832
for ($i = 1; $i -le 6; $i++) {
    $inputs += @('-i', "$($i + 165).wav")
    $mix += "[${i}:a]adelay=$($offsets[$i-1]):all=1[a$i];"
}
$mix += '[a1][a2][a3][a4][a5][a6]amix=inputs=6:normalize=0,volume=-1.5dB,apad[out]'
ffmpeg -i silent.mp4 @inputs -filter_complex $mix -map 0:v -map '[out]' -c:v libx264 -crf 16 -preset fast -pix_fmt yuv420p -c:a aac -b:a 144k -shortest -movflags +faststart -map_metadata -1 readio-studio.mp4
```
