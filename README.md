# meeting-recorder

会議を PC 上で録音し、文字起こしして、Claude で議事録にする Windows 用の個人ツール。
ボットを会議に参加させない。音声は外部に送らず、文字起こしは PC の中で行う。

![icon](assets/app.svg)

## しくみ

1. マイク(自分の声)と PC の音(相手の声)を、別々に録音する
2. 2 本を 1 本に混ぜて、faster-whisper で文字起こしする(CPU のみ、GPU 不要)
3. 文字起こしを `.vtt` で保存する
4. Claude Code(`claude -p`)で議事録にまとめ、`.md` で保存する

Zoom・Teams・Meet など、会議アプリの種類は問わない。PC から出ている音をそのまま録る。

## 必要なもの

- Windows 11
- Python 3.12 と [uv](https://docs.astral.sh/uv/)
- [Claude Code](https://claude.com/claude-code)(要約に使う。無ければ文字起こしまで)

## 準備

```powershell
uv sync
```

```powershell
Copy-Item config.example.toml config.toml
```

`config.toml` の `output_dir`(保存先)を書き換える。初回の文字起こしでは、音声認識モデル(約 1.6GB)が自動でダウンロードされる。

## 使い方

ウィンドウ版(起動するとすぐ録音が始まる):

```powershell
.venv\Scripts\pythonw.exe -W ignore -m meeting_recorder.gui
```

- 「録音を停止」で、文字起こし → 要約へ進む。終わると要約へのリンクが出る
- 起動から 10 秒以内に止めると、間違えて起動したものとして録音を捨てる
- 3 分静かな状態が続くと、止め忘れとみなして 60 秒の秒読みのあと自動で停止する
- Zoom の会議が終わったときも、60 秒の秒読みのあと自動で停止する。「録音を続ける」で取り消せる

Zoom か Google Meet(Chrome)の会議が始まったら自動で録音を始める(PC の起動時から見張る。次のサインインから有効):

```powershell
uv run --with pywin32 python scripts\install_watch.py
```

やめるときは、`shell:startup` のフォルダから「recorder-watch」を消す。

コンソール版:

```powershell
uv run python -m meeting_recorder record
```

録音済みのフォルダをやり直す:

```powershell
uv run python -m meeting_recorder process recordings\<日時>
```

## 用語

会議でよく使う略称や社名を `glossary.md` に「表記: 説明」で書いておくと、要約のときに聞き間違いがその表記に直る(例: 「DEX推進」→「DX推進」)。雛形は `glossary.example.md`。完了画面の「用語」ボタンでも開ける。直るのは要約だけで、文字起こし(`.vtt`)は聞こえたまま残る。

## 知っておくこと

- **PC の音をミュートにすると、相手の声は録れない。** 相手の声が自分に聞こえていれば、録れている。周りに音を出したくないときは、ミュートではなくイヤホンを使う
- 発言者は区別しない。録音の原本は 2 本のまま `recordings\` に残る
- スピーカーで聞いているときは、マイクに回り込んだ相手の声を自動で取り除く
- マイクは近くの動画やテレビの声も拾う。会議中は止めておく
- 文字起こしには、会議の長さの半分ほどの時間がかかる(CPU 8 スレッド、large-v3-turbo の場合)
- 録音する前に、参加者の了承を得ること

## 開発

```powershell
uv run pytest -q
```

```powershell
uv run ruff check .
```

```powershell
uv run mypy
```

構成と決まりごとは [CLAUDE.md](CLAUDE.md) にある。

## ライセンス

[MIT](LICENSE)
