# HQPlayer TCP (Port 4322) メータリングプロトコル仕様書

> [!NOTE]
> **実機検証済みドキュメント**  
> 本書に記載されている構造および挙動は、`hqp-control-601-src/ControlInterface.hpp` / `ControlInterface.cpp` の定義と、実際の HQPlayer (`127.0.0.1:4322`) からのライブパケットキャプチャにより確認・検証された仕様です。

---

## 1. プロトコル基礎仕様

| 項目 | 仕様 |
| :--- | :--- |
| **接続ポート** | `control_port + 1`（デフォルト `TCP 4322`） |
| **トランスポート層** | 生の TCP ソケット (Binary Raw TCP Stream) |
| **エンディアン** | リトルエンディアン (`<`) / `#pragma pack(1)` によるパディングなし構造 |
| **配信制御** | コマンド不要。TCP 接続で配信開始、切断で配信停止 |
| **停止時の挙動** | HQPlayer が停止状態 (`state="0"`) の間はパケットは送信されない |
| **配信タイミング** | 約 100ms 間隔で ~4 フレーム程度のバースト配信（44.1 kHz 入力時 約 43 FPS 相当） |

---

## 2. パケット構造

1 パケットは固定長 32 バイトのヘッダ `head_t` と、可変長のペイロードで構成されます。

### 2.1 ヘッダ `head_t` (32 bytes / `<IIIiffff`)

| オフセット | 型 | フィールド名 | 説明 |
| :--- | :--- | :--- | :--- |
| `0` | `uint32` (`I`) | `version` | プロトコルバージョン（実測 `1`） |
| `4` | `uint32` (`I`) | `channels` | チャンネル数（例: ステレオで `2`） |
| `8` | `uint32` (`I`) | `xformLength` | RFFT ビン数 (`N/2 + 1`、例: `1025` for `N=2048`) |
| `12` | `int32` (`i`) | `xformBits` | 入力ビット深度（負値は浮動小数点形式） |
| `16` | `float32` (`f`) | `bandwidth` | 帯域幅 (Hz)。DSD へアップサンプリング中であっても**入力ソースのナイキスト周波数**（例: 44.1 kHz 入力時は `22050.0`）を返す |
| `20` | `float32` (`f`) | `xformTime` | 変換ウィンドウ長 (秒、例: `0.02321995` ≈ `1024/44100`) |
| `24` | `float32` (`f`) | `xformGain` | 正規化ゲイン（例: `2.0`） |
| `28` | `float32` (`f`) | `reserved2` | 予約領域（`0.0`） |

### 2.2 ペイロード構造 (Per-Channel Layout)

ペイロード全体サイズ:
```text
sizeData = channels * (16 + xformLength * 4 + xformLength * 4)  [bytes]
```

チャンネル `c` (`0 .. channels - 1`) ごとに以下のブロックが連続配置されます:

1. **`data_t` (16 bytes / `<ffff`)** — すでに dBFS 単位で格納済み（無音/初期化時は `-386.0`）
   - `peakMax` (`float32`): 最大ピーク (dBFS)
   - `peak` (`float32`): 瞬時ピーク (dBFS)
   - `rms` (`float32`): 瞬時 RMS (dBFS)
   - `rmsMax` (`float32`): 最大 RMS (dBFS)
2. **`real[xformLength]` (`<{xformLength}f`)** — RFFT 出力の実部（DC `k=0` 〜 ナイキスト `k=xformLength-1`）
3. **`imag[xformLength]` (`<{xformLength}f`)** — RFFT 出力の虚部（`imag[0] == 0.0`, `imag[-1] == 0.0`）

---

## 3. スペクトル dBFS 変換式

各ビン `k` (`0 .. xformLength - 1`) の周波数と dBFS 値:

- **周波数 (Hz)**:
  $$f_k = \frac{k}{\text{xformLength} - 1} \times \text{bandwidth}$$
- **振幅 (dBFS)**:
  $$\text{mag\_sq}_k = \text{real}_k^2 + \text{imag}_k^2$$
  $$\text{dBFS}_k = 10 \cdot \log_{10}\!\left(\max\left(\text{mag\_sq}_k \cdot \text{gain}^2,\ 10^{-24}\right)\right)$$
  （`gain = xformGain` ただし `xformGain > 0` の場合、それ以外は `1.0`）
