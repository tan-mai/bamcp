# Setup vào lệnh và cảnh báo

[← README](../README.md)

AI chỉ lập kế hoạch, việc canh giá chạy hoàn toàn trên server. Cuối buổi phân tích bias, Claude gọi `save_setups(symbol, setups, replace=true)` cho từng cặp. Từ đó watcher xét từng setup trên nến **đã đóng** và gửi một tin mỗi lần setup đổi trạng thái.

Mã setup: `{SYM}-{yyyymmdd}-{L|S}-{ACC|DIST|RNG}-{pha}-{entry_event}-{n}`, vd `BTC-20261112-S-DIST-D-LPSY-1` ([chi tiết](#tên-setup-và-nhánh-kịch-bản)). Setup lưu trước bản này giữ mã cũ `BTC-20261101-A`. Tool nhận id hoặc code.

## Thiết lập sau khi deploy

1. Ở `/admin/notify`, thêm kênh Telegram / Discord (dán bot token hoặc webhook URL), đặt kênh mặc định và bấm **Gửi thử**.
2. Phía Claude: dời task phân tích bias sang 00:05 UTC và kết thúc bằng `save_setups(..., replace=true)` cho từng cặp.
3. Khi hỏi "vào được chưa", Claude đọc `get_setups` và `get_setup_events` trước, rồi mới đọc nến M5/M15 đã đóng.

## Watcher chạy thế nào

- Chạy ở giây thứ 20 sau mỗi mốc 5 phút.
- Với cặp có setup đang chạy, watcher tự kéo lại nến 5m vừa đóng từ Binance (kèm nến 15m ở mốc 15 phút nếu setup có `m15_filter`), vì bản do lịch `pull-5m` chụp ở giây thứ 5 có thể chưa chốt giá đóng và volume.
- Kéo lỗi hoặc chưa có nến thì thử lại sau 10 giây, tối đa 3 lần. Hết lượt thì xét trên dữ liệu đang có và ghi vào `errors` của lần quét.
- Khởi động lại thì xét bù tối đa 12 nến, chỉ gửi tin cần báo mới nhất.

## Trạng thái của setup

| Trạng thái | Sang | Khi | Tin |
|---|---|---|---|
| WAITING | IN_ZONE | high/low của nến giao với vùng | chỉ lần chạm đầu tiên của setup |
| IN_ZONE | WAITING | đóng ra ngoài vùng về phía cũ, chưa trigger | không |
| IN_ZONE | TRIGGERED | trigger đạt | có nếu có bước confirm |
| TRIGGERED | CONFIRMED | đóng vượt `confirm_level` trong `confirm_within` nến; không có confirm thì sang ngay | — |
| TRIGGERED | WAITING | quá `confirm_within` nến chưa confirm | "trigger hỏng" |
| CONFIRMED | ENTRY_VALID | \|close − entry\| ≤ max_chase và check_trade pass | **tín hiệu vào lệnh** |
| CONFIRMED | MISSED | giá đã vượt entry hơn max_chase | "không đuổi" |
| CONFIRMED | BLOCKED | check_trade fail | kèm lý do (không gửi lại cùng lý do trong ngày) |
| MISSED | ENTRY_VALID | giá quay lại trong max_chase và check_trade pass | có |
| ENTRY_VALID | WAITING | hết `entry_valid_candles` nến chưa khớp | "hết cửa sổ entry" |
| TRIGGERED…MISSED | FILLED | vị thế OKX mới cùng hướng, hoặc `log_trade(setup_id=...)` | có |
| chưa kết thúc | INVALIDATED / EXPIRED / CANCELLED | đóng quá `invalidate_level` (kèm M15 nếu `m15_filter`) / quá `expires_at` / `cancel_setup` hoặc `replace=true` | có |
| chưa kết thúc | PRUNED | TR liên kết xác định nhánh ngược hướng setup ([nhánh kịch bản](dashboard.md#nhánh-kịch-bản-và-xác-suất)) | gộp một tin cho cả lần loại |
| TRIGGERED…BLOCKED (tầng ladder) | INVALIDATED | giá chạm `stop` chung của ladder (`invalidated_by = stop`) | có |
| WAITING / IN_ZONE (tầng ladder) | INVALIDATED | tầng khác cùng `ladder_id` chạm stop / `invalidate_level` (lý do `ladder stop`) | mỗi tầng một tin |
| chưa kết thúc (setup con) | EXPIRED | giá chạm `target` của setup cha | có |

`expires_at` bỏ trống = **lúc tạo + 24h** (`trend_zone.setup.expiry_hours`), không còn là 23:59 ngày `bias_date`.

**Chạm lại vùng.** Giá ra khỏi vùng rồi quay lại thì không gửi tin IN_ZONE nữa (event vẫn ghi, `details.repeat = true`), nhưng trigger vẫn được xét nên TRIGGERED / ENTRY_VALID vẫn báo. Setup đã INVALIDATED thì bỏ qua hoàn toàn, giá quay lại vùng cũng không làm gì.

## Trigger

Các loại: `spring`, `utad`, `sos`, `sow`, `rejection`, `retest`, `close_above`, `close_below`.

Trigger được xét ngay trên nến chạm vùng, rồi trên mỗi nến M5 đã đóng khi còn IN_ZONE. `vol_ok` nghĩa là volume ≥ `vol_mult` × SMA(`sma_period`) volume M5. Thiếu `sma_period` nến lịch sử thì không xét, ghi event `INSUFFICIENT_DATA`.

Điều kiện volume M5 theo trigger:

| Trigger | Điều kiện volume |
|---|---|
| `spring`, `utad`, `sos`, `sow` | ≥ `vol_mult` |
| `retest` | ≤ `retest_low_vol_mult` |
| `rejection` | Khai riêng từng setup bằng `trigger_params.max_vol_mult` (test, vol thấp) và/hoặc `min_vol_mult` (stopping action, vol cao). Bắt buộc có ít nhất một ngưỡng |
| `close_above`, `close_below` | Không xét volume |

Lưu ý:

- Lúc lưu setup không kiểm tra volume, tin IN_ZONE cũng không. Volume chỉ xét lúc trigger, và tin IN_ZONE ghi rõ điều kiện đang áp dụng.
- `trigger_params` chỉ nhận tham số mà trigger đó đọc, khai thừa thì `save_setups` từ chối (xem docstring).
- Điều kiện viết trong `note` không có tác dụng.

## Tham số theo cặp

Thứ tự ưu tiên: `trigger_params` của setup, rồi `setup_params` của cặp (bảng SQLite), rồi `watcher.defaults`.

- Mỗi lần khởi động, cặp nào chưa có dòng trong bảng thì được ghi từ khối `setup_params` của `config.yaml`. Tham số từng chỉnh tay trong `alerts/config.json` được giữ.
- Dòng đã có không bị ghi đè, kể cả khi sửa `config.yaml`, nên muốn đổi thì sửa ở `/admin/alerts` (có hiệu lực ngay).
- `rejection_test_max_vol` và `rejection_stopping_min_vol` chỉ là số gợi ý. Watcher không đọc trực tiếp, Claude lấy từ `get_setup_params` rồi khai vào `trigger_params` của setup.

## Xu hướng khung lớn và cổng HTF

`get_context` trả mỗi khung (#TREND-ZONE):

```json
"structure": {"trend": "down", "last_highs": [62206.9, 61479.0], "last_lows": [57256.5, 50818.9],
              "rule": "LH+LL", "source": "fractal"},
"atr14": 812.4
```

- So 2 swing high và 2 swing low gần nhất (`swing_highs` / `swing_lows`): đỉnh **và** đáy thấp dần là `down` (`LH+LL`), cao dần cả hai là `up` (`HH+HL`), còn lại `range` (`mixed`). Không dùng `close_position_pct`. Thiếu swing thì `trend = null`.
- Khung 1d: cặp bật Gann và `get_swing_state(1d)` có kết quả thì `trend` lấy từ đó, `source = gann_swing_state`, `rule` ghi `"(trend: gann swing_state 1d)"`. `last_highs` / `last_lows` vẫn là swing fractal.
- `atr14` là ATR Wilder 14 trên nến đã đóng.
- `htf_gate = {w, d, h4, bias, gate_reason}`: `bias = short` khi (W down và D down) hoặc (D down và H4 down), `long` đối xứng, còn lại `neutral`. Ví dụ `gate_reason`: `"D down (LH 62206.9→61479) + H4 down"`.

Lúc lưu setup, server tự ghi `htf = {w, d, h4, bias, gate_reason, plan_bias}`: W/D/H4 là `structure.trend` ở trên, `bias` là cổng HTF, `plan_bias` là `direction` của `save_bias` ngày `bias_date`. `htf_counter` liệt kê các khung ngược hướng setup. Tin IN_ZONE, TRIGGERED, ENTRY_VALID, MISSED, BLOCKED và trang admin hiện nhãn `NGƯỢC ...` cùng dòng `Khung lớn`.

**Cổng HTF** (`trend_zone.htf_gate.enabled`, mặc định bật). Bị từ chối thì nằm trong `rejected[]` kèm lý do bắt đầu bằng `ngược HTF`:

| Điều kiện | Kết quả |
|---|---|
| `htf.bias = short`, setup long | Từ chối, **trừ khi** TR liên kết có `SOS` hoặc `JAC` `confirmed`: khi đó nhận nhưng chỉ với `entry_event` `LPS` / `BU`, gắn `counter_htf = true`, `capital_cap_pct = 30` |
| `htf.bias = long`, setup short | Đối xứng: ngoại lệ khi TR có `SOW` confirmed, chỉ `LPSY` |
| `branch = range` | Chỉ nhận khi `htf.d = range`. D có xu hướng thì range-setup cùng chiều D được nhận (coi như LPS / LPSY, có warning), ngược chiều D bị từ chối |

Setup `counter_htf` có nhãn `NGƯỢC HTF — vốn tối đa 30% hạn mức` trong tin và trên dashboard.

## Kiểm tra vùng theo ATR

Lúc `save_setups`, chỉ **cảnh báo** (`warnings[]`), chưa từ chối. Ngưỡng sửa ở `/admin/alerts`, `0` = tắt.

| Kiểm tra | Ngưỡng mặc định |
|---|---|
| Độ rộng vùng `zone_high − zone_low` | ≥ 0.5 × ATR(H1) |
| Khoảng cách `entry → stop` | ≥ 1.0 × ATR(M15) |
| Giá hiện tại tới cạnh gần nhất của vùng | ≤ 2.0 × ATR(H4), trừ `entry_event` SOW / SOS / JAC |

Setup lưu kèm `atr_h4`, `atr_h1`, `atr_m15`, `dist_atr_h4`, `dist_pct` tại lúc tạo (dùng cho thống kê `avg_dist_atr_h4`).

## Chia tầng entry

| Trường | Ý nghĩa |
|---|---|
| `ladder_id` | Khoá nhóm, vd `BTC-20261205-S-LPSY-A`. Các tầng phải cùng hướng, `stop`, `target`, `invalidate_level`, không trùng `tier` (sai thì từ chối) |
| `tier` | `1` nông, `2` giữa, `3` sâu. Bắt buộc khi có `ladder_id` |
| `capital_pct` | % hạn mức cho tầng (gợi ý 30/40/30). Tổng > 100% thì cảnh báo |

- Mỗi tầng theo dõi độc lập (trigger / confirm như cũ). Label thêm hậu tố `· T{tier}/{n}`.
- Một tầng đã trigger chạm `stop`, tầng `FILLED` mà giá chạm `stop`, hoặc một tầng `INVALIDATED` (quá `invalidate_level`): các tầng còn `WAITING` / `IN_ZONE` cùng `ladder_id` chuyển `INVALIDATED`, lý do `ladder stop`.
- Tin FILLED của tầng ghi `Tầng x/3 – còn y tầng chờ`. Dashboard gom các tầng cùng `ladder_id` thành một nhóm.

## Breakout SOW / SOS

- `trigger_type` `sow` / `sos` không khai `max_chase` thì `max_chase = 1.0 × ATR(M15)` tại nến trigger (`state.max_chase_src = atr_m15`), thay số tính từ R:R. Có khai `max_chase` thì giữ cách cũ.
- `ENTRY_VALID` của SOW / SOS chỉ cho **50%** vốn (`trend_zone.breakout.first_pct`). Tin ghi `Vào 50% vốn · 50% còn lại chờ LPSY con ...`. `check_trade` vẫn chấm R:R tại giá đó.
- Khi trigger (không hỏng trong cùng lô), server tự tạo setup con và gửi tin `SOW trigger → đã tạo LPSY con <label>` (event `CHILD_SETUP` trên setup cha):

| | SOW → LPSY | SOS → LPS |
|---|---|---|
| Vùng | `[close + 0.5 × thân, open]` của nến trigger | `[open, close − 0.5 × thân]` |
| Entry | cạnh dưới vùng (50% thân) | cạnh trên vùng (50% thân) |
| Stop | high nến trigger + 0.25 × ATR(M15) | low nến trigger − 0.25 × ATR(M15) |
| `invalidate_level` | high nến trigger | low nến trigger |
| Trigger | `retest` (hồi về vùng vol thấp, đóng lại dưới / trên vùng) | như trên |

  `target` = target của cha, `capital_pct` = phần còn lại (50%), `parent_code` = mã setup cha, `branch` như cha. Hết hạn sau 24h hoặc khi giá chạm target của cha. Nến H1 hồi đầu tiên sau trigger đã đóng (nến tăng với SOW, nến giảm với SOS) thì đỉnh / đáy của nó thu hẹp vùng nếu hẹp hơn (event `ZONE_ADJUSTED`, chỉ khi setup con còn `WAITING`). Setup con không đạt `min_rr` thì không tạo, tin `CHILD_SETUP` ghi lý do.

## Phân tích lại theo sự kiện

Sau mỗi lần quét, watcher xét từng cặp (cặp có setup đang chạy và `watch_symbols`):

| Mã | Điều kiện |
|---|---|
| `NEW_H1_SWING` | swing high / low H1 mới (cao / thấp nhất 3 nến mỗi bên) xác nhận sau lần `save_bias` gần nhất |
| `TR_BREAK` | nến H1 đã đóng nằm ngoài TR khoá > 1.0 × ATR(H4). Có swing H1 mới ngoài TR thì `redraw_required = true` |
| `PLAN_STALE` | không còn setup active, hoặc mọi setup active cách giá hiện tại > 2.0 × ATR(H4). Một lần cho mỗi kế hoạch (bias / setup mới) |
| `SETUP_DONE` | setup chuyển `FILLED` / `INVALIDATED` / `MISSED` |

- Mỗi sự kiện ghi một lần vào `replan_events`, đọc bằng `get_replan_events(symbol, since)`. Các sự kiện mới của một cặp trong lần quét gộp thành **một** tin `Cần phân tích lại {SYM}: {mã} …` (loại tin `REPLAN`, route ở [`/admin/notify`](notify.md)).
- `replan_webhook` (nhập ở `/admin/alerts`): POST JSON `{symbol, codes, events, dashboard_url, hint}`. Cooldown 2h / cặp, tối đa 4 lần / ngày / cặp (kể cả lần lỗi). Sự kiện bị cooldown chặn được gửi ở lần gọi kế tiếp. URL không bao giờ trả qua tool.
- `redraw_required` (`TR_BREAK` + swing H1 mới ngoài TR): vẽ lại TR ngay, không chờ 24h nến M15. TR mới được dựng từ ≥ 48 nến H1 (`tr.timeframe = "1h"`) cho tới khi đủ 24h nến M15; `save_scenarios` cảnh báo khi TR khung 1h chưa đủ 48 nến.

## Tên setup và nhánh kịch bản

Mỗi setup thuộc một nhánh kịch bản và có tên đọc là hiểu, không cần mở `note`.

| Trường | Giá trị | Bắt buộc |
|---|---|---|
| `branch` | `accumulation` (chỉ long), `distribution` (chỉ short), `range` (cả hai, fade biên trong pha B) | có |
| `entry_event` | Long: `SPRING`, `SHAKEOUT`, `TEST`, `SOS`, `JAC`, `LPS`, `BU`, `ST_B`. Short: `UT`, `UTAD`, `TEST_D`, `SOW`, `LPSY`, `ST_D` | có |
| `ref_event` | Sự kiện tham chiếu dạng `TYPE#n`, vd `SOW#1`, `SC#1` | không |
| `label` | Tên hiển thị. Bỏ trống thì server sinh | không |

`save_setups` từ chối setup khi thiếu `branch` / `entry_event`, `branch` không cho hướng đó, hoặc `entry_event` là điểm vào của hướng ngược lại (vd long `UTAD`).

- **Mã**: `{SYM}-{yyyymmdd}-{L|S}-{ACC|DIST|RNG}-{pha}-{entry_event}-{n}`. Pha là `current_phase` của TR lúc tạo, chưa có thì `X`. `n` đếm từ 1 cho cùng tiền tố.
- **Label tự sinh**: `BTC 12/11 · SHORT · PHÂN PHỐI · Pha D · LPSY sau SOW#1 · 72400–72740`. Hiện trên dashboard, trong tin Discord/Telegram (dòng ngay dưới mã), và trả về trong `get_setups`, `get_chart_data`, `get_setup_events`. Setup cũ không có label thì ghép từ các trường đang có.
- `event_ref` khác loại `entry_event`, hoặc `ref_event` dạng `TYPE#n` chưa có trên TR, chỉ cảnh báo.
- TR liên kết đã xác định nhánh thì setup ngược nhánh bị từ chối.

## Liên kết TR khoá

Setup chỉ trỏ tới TR, không chép lại cấu trúc Wyckoff. Pha và sự kiện nằm trên TR ([dashboard.md](dashboard.md#tr-khoá-và-wyckoff)).

- `tr_id`: bỏ trống là TR đang hiệu lực của cặp. TR không tồn tại hoặc của cặp khác thì setup bị từ chối.
- `event_ref`: event setup đang giao dịch, dạng `TYPE#n` (`TEST#3`) hoặc `TYPE`. Được phép trỏ tới event chưa xảy ra.
- `expects`: event kỳ vọng nếu setup đúng, ví dụ `LPS`.
- `phase`: server tự ghi `current_phase` của TR lúc tạo setup.
- `tr_high`, `tr_low`, `tr_since` lấy từ TR liên kết. Khai khác TR thì bị thay bằng số của TR và trả `warnings`. Không có TR thì giữ số khai như trước.
- `event_ref` hoặc `expects` không khớp `schematic` của TR (ví dụ `UTAD` trên TR tích luỹ) chỉ cảnh báo.

Thẻ setup trên dashboard hiện thêm một dòng, ví dụ "Pha C · giao dịch TEST 3 · kỳ vọng LPS".

## Lúc nào `save_setups` từ chối

**`max_chase` không còn khả thi.** `max_chase` hiệu lực = min(khai báo, x_max), với x_max giữ R:R tại giá vào thực tế ≥ `min_rr` của cặp. Với lệnh long: `((T−E) − m(E−S)) / (1+m)`. x_max ≤ 0 thì `save_setups` từ chối setup đó. Ví dụ E 67500, S 67050, T 68400, m 1.5 → 90.

**`invalidate_level` đã bị phá.** Tại giá hiện tại (long: giá ≤ mức, short: giá ≥ mức, lấy giá đóng mới nhất) thì `save_setups` từ chối, vì lưu vào cũng bị huỷ ngay nến đầu. Setup breakout có `invalidate_level` nằm bên kia giá thì khai `confirm_type`: cờ `invalidate_after_confirm` mặc định bật, mức này chỉ được xét sau khi đã có nến đóng đạt `confirm_level` (chốt vào `state.confirm_reached`, không mất đi).

## Thông báo

Kênh, route theo cặp, lọc mức độ, chống trùng, gom tin, giờ yên lặng và fallback: xem [notify.md](notify.md). Mỗi event có loại tin riêng (`IN_ZONE` → `ENTRY_IN_ZONE`, `TRIGGERED` → `ENTRY_TRIGGERED`, `ENTRY_VALID` → `ENTRY_CONFIRMED`...).

- Gửi lỗi thì thử lại sau 2s, 5s, 15s, rồi chuyển sang kênh mặc định (fallback). Vẫn lỗi thì ghi `notify_error`, không chặn watcher.
- Cảnh báo hệ thống, mỗi loại tối đa 1 lần/giờ: `PLAN_MISSING` (tới `plan_deadline_utc` mà cặp trong `watch_symbols` chưa có setup hôm nay) và `FETCHER_STALE` (quá 15 phút không có nến 5m mới). Hai tin này dùng `symbol = "*"`, nên vào kênh System nếu có route `* + *`.

## Khớp lệnh OKX

Mỗi lượt quét, cặp có setup từ TRIGGERED trở đi thì đọc vị thế. Vị thế mới mở sau lúc trigger, cùng hướng → FILLED cho setup có entry gần giá mở nhất. Không setup nào khớp → tin "lệnh mở ngoài kế hoạch". Mã OKX theo `watcher.okx_symbol_map`.

## Trang `/admin/alerts`

- Ô tóm tắt kênh thông báo kèm link sang [`/admin/notify`](notify.md#trang-adminnotify): kênh, route, gửi thử nằm ở trang đó.
- Watcher bật/tắt, `watch_symbols`, `plan_deadline_utc`, bảng tham số mặc định và override theo cặp.
- Mục **#TREND-ZONE**: cổng HTF, ngưỡng ATR, breakout SOW/SOS, hạn mặc định của setup, phân tích lại theo sự kiện, `replan_webhook`, khung mô phỏng chấm điểm; kèm bảng sự kiện cần phân tích lại trong 24h. Giá trị khởi tạo ở khối `trend_zone` của `config.yaml`.
- Danh sách setup theo ngày/trạng thái, timeline event, huỷ, form tạo setup tay.

Tham số theo cặp lưu vào bảng `setup_params`, phần còn lại vào `alerts/config.json`, đều có hiệu lực ngay.

## Tương thích bản cũ

- Setup tạo trước khi có hướng khung lớn thì không có nhãn `NGƯỢC ...`.
- Setup lưu trước khi có `invalidate_after_confirm` giữ hành vi cũ.
- Setup lưu trước khi có `branch` giữ mã cũ và để trống `branch`, `entry_event`; `label` được ghép lúc đọc.
- Setup lưu trước #TREND-ZONE: `htf.bias` là direction của `save_bias` (nghĩa cũ), `counter_htf` = `null` (nhóm `chua_co` trong thống kê), không có ATR lúc tạo. Review chấm theo cách cũ được tính lại ở lần gọi `get_review_stats` kế tiếp.
