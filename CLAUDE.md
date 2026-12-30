# meeting-recorder

会議を PC 上で録音し、文字起こしして、Claude で議事録にする個人用ツール。ボットを会議に参加させない。

流れ: 録音(マイクと PC の音を別々に) → 2 本を 1 本に混ぜる → 文字起こし(PC 上、faster-whisper) → `.vtt` を保存 → `claude -p` で要約 → `.md` を保存。
保存先は work-memory-archive の受け口で、週 1 の取り込みで検索できる記録になる。

発言者は区別しない(2026-12-29 に本人が「誰の発言かは重要でない」と判断)。自席でも会議室でも同じ 1 つの起動で使う。

## 環境

- Windows 11 専用(WASAPI ループバックと `msvcrt` を使う)。GPU なしの CPU で動かす前提。
- Python 3.12、パッケージ管理は uv。依存は `pyproject.toml`(faster-whisper 1.2.1、PyAudioWPatch 0.2.12.9、numpy)。
- 要約は Claude Code の `claude -p`(契約の利用枠を使う。API キーは使わない)。

## コマンド

| 目的 | コマンド |
|---|---|
| 依存の導入 | `uv sync` |
| テスト | `uv run pytest -q` |
| 静的解析 | `uv run ruff check .` |
| 整形 | `uv run ruff format .` |
| 型チェック | `uv run mypy` |
| 録音して最後まで | `uv run python -m meeting_recorder record` |
| 録音済みをやり直す | `uv run python -m meeting_recorder process recordings\<日時>` |
| 要約だけやり直す | `uv run python -m meeting_recorder summarize "<.vtt のパス>"` |
| 録音デバイスの手動確認 | `uv run python scripts\live_check.py 12 run\live <再生する wav>`(`PYTHONPATH` にこのフォルダを指定) |

| ピン留め用のショートカットを作る | `uv run --with pywin32 python scripts\install_shortcut.py`(デスクトップに「recorder」を作り、右クリックの「用語を編集」を登録する) |
| ウィンドウ版を起動 | `.venv\Scripts\pythonw.exe -W ignore -m meeting_recorder.gui`(試すときは `--config run\test-config.toml` を付ける) |
| Zoom と Google Meet の見張りを PC の起動時に始める | `uv run --with pywin32 python scripts\install_watch.py`(スタートアップに「recorder-watch」を作る。やめるときはそれを消す) |

ふだん使うのはウィンドウ版で、タスクバーにピン留めした「recorder」は上の `pythonw.exe` を直接指す(黒い画面は出ない)。ピン留めはプログラムからはできず、本人が手で行った。起動の仕方を変えたら、ピン留めのやり直しを案内する。起動するとすぐ録音が始まる。
`start.cmd` は黒い画面版(`record`)の起動用で、ウィンドウが開かないときの予備。

## 構成

```
meeting_recorder/
  model.py       Utterance、トラック名、.vtt に付ける固定ラベル
  config.py      config.toml の読み込み
  pcm.py         16kHz モノラルへの変換、無音の埋め合わせの計算、2 本の混合(mix)
  record.py      録音(TrackWriter は PCM 書き込み、Recorder はデバイスの開閉)
  transcribe.py  faster-whisper の呼び出し
  transcript.py  .vtt の組み立て、ファイル名
  summarize.py   claude -p の呼び出しと結果の判定
  cli.py         record / process / summarize(黒い画面版)
  session.py     ウィンドウ版の録音と処理(別スレッドで動く。Tk は呼ばない)、無音の警告の判定
  gui.py         ウィンドウ(tkinter)。Tk に触るのはメインスレッドだけ
  watch.py       Zoom か Google Meet の会議が始まったらウィンドウ版を起動する見張り、二重録音を防ぐ名前の取り合い
prompts/minutes.md  議事録の指示文(書式を変えたいときはここ)
glossary.md         会議でよく使う用語(「表記: 説明」。git 管理外。雛形は glossary.example.md)
scripts/            手動確認用のスクリプト
assets/             ショートカットのアイコン
recordings/         録音の原本(mic.pcm・loop.pcm・meta.json。git 管理外)
run/                テスト用の出力と claude の作業フォルダ(git 管理外)
```

## 決まりごと

- 録音は常にマイク(mic)と PC の音(loop)の 2 本を別々に残す。混ぜるのは文字起こしの直前(`pcm.mix`)。原本が 2 本あれば、発言者の区別をあとから戻せる。
- `pcm.mix` は、PC の音が鳴っている間の小さなマイク音を捨てる。スピーカーの音がマイクに回り込むと、でたらめな文として二重に文字起こしされるため(実際に起きた)。しきい値は `BLEED_RATIO`。捨てるのは、その録音で回り込みが実際に起きているときだけ(`_LEAK_RATIO` で判定)。ヘッドセットでは回り込みが無く、捨てると相手と同時に話した小さな声まで消えるため。
- 録音は 16kHz モノラルの生 PCM(ヘッダなし)で書く。プロセスが強制終了しても録音が残るようにするため。
- 各トラックの長さは実時間に合わせる。ループバックは PC が無音の間データが来ないので、`silence_to_insert` で無音を埋める。これを外すと 2 本の時刻がずれる。
- `.vtt` の本文は「会議: 発言」、ファイル名は `YYYY-MM-DD HH-MM 会議名`。work-memory-archive の受け口の入力形式(`work-memory-archive\docs\meetings-inbox.md`)に合わせている。固定ラベルを外さない。受け口は本文の最初の「:」で話者と発言を分けるので、ラベルが無いと「開始は10:30です」が話者「開始は10」と読まれる。
- 要約のファイル名は `_` で始める。受け口は `_` で始まるファイルを取り込まないので、要約が「話者の発言」として誤って取り込まれない。
- `claude -p` は終了コード 0 でも失敗していることがある。成否は JSON の `is_error` で判定する(`summarize.parse_result`)。
- 用語(`glossary.md`)は要約のときに Claude へ渡す。文字起こしには渡さない。音声認識に単語の一覧を渡しても結果が変わらなかったため(2026-12-30 に `hotwords` と `initial_prompt` を実測。「DEX」は「DX」と教えても「DEX」のまま)。直るのは要約だけで、`.vtt` は聞こえたままになる。一覧に無い語は、これまでどおり推測で直さない。完了画面の「用語」ボタンで開く。
- タスクバーの右クリックの「用語を編集」は `gui.py --glossary` を呼ぶ(録音せずに `glossary.md` を開くだけ)。ピン留め・ウィンドウ・右クリックの項目は `gui.APP_ID` で結び付いている。この値を変えたら `scripts/install_shortcut.py` を実行し直し、ピン留めをやり直す。pywin32 はこのスクリプトだけが使うので、依存には入れない。
- ウィンドウ版の取り消し: 録音開始から 10 秒以内に停止または×を押すと、間違えて起動したものとして録音を捨てて閉じる(文字起こしも要約もしない)。「取り消す」ボタンはいつでも使え、1 分を過ぎたら確認を出す。秒数は `gui.py` の `DISCARD_WITHIN` と `CONFIRM_CANCEL_AFTER`(2026-12-29 に本人が希望)。
- ウィンドウ版の停止忘れ対策: 3 分静かなら最前面に出て 60 秒の秒読みをし、応答が無ければ停止して文字起こしへ進む。秒読み中に音がすれば自動で取り消す。黙って止めないのは、会議中の沈黙で録音が終わると取り返しがつかないため(2026-12-30 に本人が選択)。「静か」は、PC の音が無音で、かつマイクにふだんの雑音の 3 倍を超える音が無いこと(`session.Quiet`)。周りの物音があると静かにならないので、録音が 4 時間に達したときも同じ秒読みを出す。秒数は `gui.py` の `QUIET_FOR`・`COUNTDOWN`・`MAX_LENGTH`。
- Zoom の自動起動は、マイクの使用ではなく会議画面のウィンドウの種類(`watch.MEETING_WINDOW`)で判定する。マイクの使用で見ると、冒頭が欠け、マイクをつながない会議で始まらないため(2026-12-30 に本人と決定)。Zoom の更新でこの名前が変わると、黙って起動しなくなる。Google Meet は Chrome のウィンドウの題名「Meet - 会議名」で判定する(`watch.meet_name`)。Chrome のマイクの使用記録は、会議中も反応しなかった(2026-12-30 に実測)。題名は表のタブの分しか見えないので、同じ会議名が 10 分以内に戻ってきたら同じ会議とみなす。対象は Zoom と、Chrome で開く Meet だけ。自動で起動した画面は後ろに隠れるので(実際に起きた)、`--announce` で最初の 10 秒だけ最前面に出す。
- 録音中に Zoom の会議が終わったら(10 秒続けて見えなくなったら)、同じ 60 秒の秒読みを出して停止する(`watch.ZoomEnd`。2026-12-30 に本人が希望)。静かなときの秒読みと違い、音がしても取り消さない。Zoom に戻るか「録音を続ける」で取り消す。Meet では行わない。別のタブに移っただけでも終わったように見えるため。
- 録音中は `watch.RECORDING` の名前を持ち、2 つ目の録音を始めない。録音を終えた時点で手放すので、文字起こし中でも次の会議は録れる。
- ウィンドウ版は `pythonw.exe` で動くので標準出力が無い。`gui.py` の末尾で出力を捨てている。これを外すと、ライブラリが進み具合を書き出したときに落ちる。
- ウィンドウ版は起動時に `gui.sharpen()` を呼ぶ。外すと、表示倍率が 100% でない画面で文字がにじむ(実際に起きた)。
- テストは外から見える振る舞いを確かめる。録音デバイスと音声認識モデルはテストで呼ばない。

## 禁止・非推奨

- プロジェクトをパスの長い場所に置かない。onnxruntime の DLL 読み込みが失敗する(実際に起きた)。
- PC の音をミュートにして録音しない。ループバックが無音になる(実際に起きた)。ハウリングを避けたいときはイヤホンを挿す。
- `config.toml` はコミットしない(保存先が入る)。雛形は `config.example.toml`。
- `glossary.md` はコミットしない(取引先の名前が入る)。
- 音声の原本を受け口(inbox)に置かない。
