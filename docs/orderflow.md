# Order flow kiểu Bookmap

[← README](../README.md)

Dashboard vẽ order flow chồng lên chart nến, và Claude đọc cùng dữ liệu đó dưới dạng số qua tool MCP:

| Thành phần | Ý nghĩa | Nguồn |
|---|---|---|
| Heatmap thanh khoản | Lệnh limit đang chờ theo thời gian × giá, càng nóng càng lớn | Sổ lệnh (chỉ có từ lúc collector chạy) |
| Bong bóng | Lệnh market lớn đã khớp: xanh mua chủ động, đỏ bán chủ động, diện tích tỉ lệ khối lượng | aggTrade |
| CVD | Delta tích luỹ (mua chủ động − bán chủ động), pane phụ dưới chart | aggTrade |
| Volume Profile | Khối lượng khớp theo giá trong vùng đang xem, kèm POC / VAH / VAL | aggTrade |
| COB | Sổ lệnh hiện tại (bid / ask) ở cột phải | Sổ lệnh |

## Cách hoạt động

```
Binance ── depth@100ms (wss .../public/stream) ──┐
        ── aggTrade    (wss .../market/stream) ──┤
        ── REST snapshot / aggTrades ────────────┤
                                                 ▼
                         bamcp-orderflow (process riêng)
                                                 │ ghi
                                                 ▼
                                   orderflow.db (SQLite riêng, WAL)
                                                 │ đọc
                        ┌────────────────────────┼─────────────────────┐
                        ▼                        ▼                     ▼
              /setup-dashboard          tool MCP order flow      /admin/orderflow
```

- **Collector là process riêng**, không chạy trong server MCP. Collector dừng hay lỗi thì `/mcp` và dashboard vẫn chạy, chỉ là dữ liệu order flow cũ đi. Tool trả `data_coverage`, trang admin và menu Lớp báo rõ.
- Một process lo mọi cặp. Mỗi market có hai kết nối combined stream. Binance tách đường dẫn WebSocket USDⓈ-M futures từ 2026-04-23: depth ở `/public`, aggTrade ở `/market`, đường cũ `/ws`, `/stream` trên host gốc không còn dùng được. Spot vẫn ở `wss://stream.binance.com:9443/stream`.
- **Sổ lệnh cục bộ** đồng bộ đúng thuật toán Binance: buffer event, lấy snapshot REST, bỏ event cũ, event đầu phải phủ `lastUpdateId`, futures kiểm `pu`, spot kiểm `U = u trước + 1`. Sai thì resync và ghi gap. Mức giá xa giá hiện tại chỉ phản ánh lệnh quan sát được từ lúc theo dõi, vì snapshot REST chỉ có quanh giá. Chỉ lưu trong `depth_range_pct`.
- **Lệnh khớp** khử trùng theo `agg_trade_id` (lưu id cuối cho từng cặp). Nối lại sau mất mạng hay restart thì lấy bù phần thiếu qua REST `fromId`, nên mỗi lệnh chỉ được cộng một lần. Thiếu quá 200 trang REST thì ghi gap `trades`, tính từ lệnh cuối đã ghi trong DB (của lần chạy trước hoặc backfill) tới lệnh đầu tiên nhận lại. Chạy backfill phủ khoảng đó là lấp đủ và gap tự bỏ.
- Tự nối lại với backoff 1s → 60s, chủ động nối lại sau 23 giờ (Binance ngắt ở mốc 24 giờ). Mỗi lần nối lại hay resync ghi vào `orderflow_gaps`. Heartbeat ghi `orderflow_status` mỗi 10 giây.
- Snapshot heatmap mỗi `snapshot_interval_sec`: gom bucket quanh mid, hai mảng float32 nén zlib. Collector gộp sẵn trung bình 10s / 60s / 300s (`ob_snapshots_agg`) để heatmap khoảng dài không phải giải nén hàng chục nghìn snapshot. Trung bình có trọng số nên kết quả vẫn là trung bình các snapshot của từng cột.

## Cài và chạy

**Docker** (cách deploy hiện tại). `docker-compose.yml` và `docker-compose.prod.yml` có thêm service `bamcp-orderflow`: cùng image, cùng volume `bamcp_data`, chạy `python orderflow_collector.py`. Healthcheck dùng `python orderflow_collector.py --health`, kiểm heartbeat trong DB. Healthcheck mặc định của image gọi cổng 8848 nên không dùng được cho collector. Service này không mở cổng, không cần nối vào mạng Traefik, chỉ cần ra internet tới Binance. Trên panel không dùng compose thì tạo thêm một container cùng image và cùng volume, đặt lệnh `python orderflow_collector.py`.

**systemd** (cài thẳng trên VPS):

```bash
sudo cp bamcp-orderflow.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now bamcp-orderflow
journalctl -u bamcp-orderflow -f
```

Unit có `Restart=always`. Log ra stderr (`docker compose logs bamcp-orderflow` / `journalctl`) và ghi thêm file `<data_root>/orderflow/logs/collector.log`, rotate 10 MB × 3 file.

**Chạy thử trên máy:**

```powershell
.venv\Scripts\python orderflow_collector.py --run-seconds 600   # chạy 10 phút rồi tự dừng
.venv\Scripts\python orderflow_collector.py --health            # exit 0 khi heartbeat còn mới
```

Cần thêm hai thư viện trong `requirements.txt`: `websockets` cho collector và `numpy` cho heatmap, tường và hấp thụ.

## Cấu hình

Khối `orderflow:` trong `config.yaml` là giá trị khởi tạo. Sửa ở trang **/admin/orderflow** thì bản mới ghi vào `paths.orderflow_config_file` (mặc định `orderflow/config.json` trên volume) và thắng khối yaml. Collector kiểm tra `mtime` của cả hai file mỗi 30 giây và áp dụng không cần restart: bật / tắt cặp thì subscribe / unsubscribe, đổi tham số thì có hiệu lực từ snapshot kế tiếp. File sai thì log lỗi và giữ cấu hình cũ. Trang admin cũng từ chối lưu giá trị sai.

| Trường | Ý nghĩa | BTC | ETH | XAU |
|---|---|---|---|---|
| `market` | `futures` (USDⓈ-M) hoặc `spot` | futures | futures | futures |
| `bucket_size` | Bước giá gom heatmap và footprint | 10 | 1 | 0.5 |
| `depth_range_pct` | Chỉ lưu sổ lệnh trong mid ± khoảng này | 0.03 | 0.03 | 0.02 |
| `snapshot_interval_sec` | Chu kỳ snapshot heatmap | 2 | 2 | 2 |
| `footprint_res_sec` | Độ phân giải footprint, phải chia hết 60 | 5 | 5 | 5 |
| `big_trade_min_qty` | Ngưỡng bong bóng, đơn vị base asset | 5 | 100 | 10 |
| `bubble_merge_ms` | Gộp aggTrade cùng phía liên tiếp trong khoảng này thành một lệnh, giá là VWAP | 200 | 200 | 200 |
| `wall_k` | Tường = qty ≥ k × median qty các bucket cùng phía trong range | 5 | 5 | 5 |
| `absorption_min_qty` | Ngưỡng khối lượng chủ động cho sự kiện hấp thụ | 50 | 1000 | 100 |

Số mặc định của XAU đo từ dữ liệu thật: tick 0.01, giá khoảng 3,900, khoảng 683 nghìn aggTrade mỗi ngày (2026-11-12), p99 một lệnh khoảng 4.8 oz. Ngưỡng bong bóng và hấp thụ là điểm khởi đầu, chỉnh theo thị trường.

Thời hạn lưu (`retention`, job chạy trong collector lúc 00:10 UTC hằng ngày, xong thì `PRAGMA incremental_vacuum`):

| Dữ liệu | Giữ |
|---|---|
| `ob_snapshots` và bản gộp sẵn | `heatmap_days` = 14 |
| `trade_footprint` res nhỏ (5s) | `footprint_5s_days` = 30, trước khi xoá gộp sang res 60s |
| `trade_footprint` res 60s | `footprint_60s_days` = 365 |
| `big_trades` | `big_trades_days` = 180 |
| `orderflow_gaps` | `gaps_days` = 365 |
| `liquidity_walls` (đợt đã kết thúc) | `walls_days` = 90 |

Tham số kỹ thuật chỉ sửa trong yaml: `db_path`, `tmp_dir`, `log_dir`, `endpoints.<market>` (URL Binance), `heatmap_agg_levels`, `trade_gap_max_pages`, `reconnect_hours`.

## Dung lượng và tài nguyên

Đo thật trên máy dev, collector chạy BTCUSDT, ETHUSDT, XAUUSDT futures với cấu hình mặc định ở trên (2026-11-14):

| Đo | Kết quả |
|---|---|
| DB sau 4 giờ đầu, 3 cặp | 34 MB (khoảng 8.5 MB mỗi giờ, chưa có bản gộp sẵn) |
| BTC mỗi ngày | heatmap 72 MB + gộp sẵn 18 MB + footprint 6 MB + bong bóng 0.3 MB ≈ **96 MB** |
| ETH mỗi ngày | 26 + 6 + 4 + 0.5 ≈ 37 MB |
| XAU mỗi ngày | 54 + 13 + 3 + 0.1 ≈ 70 MB |
| Ổn định với thời hạn mặc định | khoảng 1.3 GB BTC, 0.5 GB ETH, 1 GB XAU, cộng footprint 60s và bong bóng của năm |
| RAM collector, 3 cặp | 111 MB working set (khoảng 37 MB mỗi cặp) |
| CPU collector, 3 cặp | 2.6% một core |

Heatmap BTC lớn hơn ước tính ban đầu (40–60 MB/ngày) vì với ±3% và bucket $10 mỗi snapshot có khoảng 405 bucket, nén còn khoảng 1.6 KB. Muốn nhẹ hơn: giảm `depth_range_pct` (0.02 bớt khoảng 1/3), tăng `bucket_size`, tăng `snapshot_interval_sec`, hoặc giảm `heatmap_days`.

## Backfill lệnh khớp

Heatmap **không backfill được**, vì Binance không có lịch sử sổ lệnh miễn phí. Lệnh khớp thì backfill được:

- Trang admin, mục **Backfill aggTrades**: chọn cặp, từ ngày, đến ngày (ngày UTC, tối đa 90 ngày mỗi lần). Tiến độ hiện ngay bên dưới.
- Claude: `backfill_orderflow(symbol, from_date, to_date)`, xem tiến độ bằng `get_orderflow_status`.
- Tay: `.venv\Scripts\python orderflow_backfill.py --symbol BTCUSDT --from 2026-11-07 --to 2026-11-13`

Ngày cũ tải file daily trên data.binance.vision về `tmp_dir`, xử lý xong thì xoá. Hôm nay, và ngày file chưa đăng (thường là hôm qua), dùng REST `aggTrades`: tìm mốc bằng cửa sổ ≤ 1 giờ rồi lật trang `fromId`, đọc `X-MBX-USED-WEIGHT-1M` để không vượt rate limit. Backfill ghi đè theo khoảng nên chạy lại bao nhiêu lần số dòng vẫn vậy. Ghi xong một khoảng thì bỏ phần gap `trades` nằm trong khoảng đó (gap vắt qua mép thì cắt, giữ phần ngoài; gap sổ lệnh không đụng tới), số gap đã bỏ ghi ở `gaps_cleared` trong kết quả job. Phần hôm nay dừng trước mép ghi của collector đang chạy 60 giây, nên hai bên không bao giờ cùng ghi một bucket. Collector đang tắt thì backfill đẩy `last_agg_id` tới lệnh cuối, lần chạy sau lấy bù từ đó. Footprint ghi res 5s nếu ngày còn trong `footprint_5s_days`, cũ hơn thì ghi res 60s. Job chạy process riêng nên không chiếm CPU của server MCP.

Đo thật: 7 ngày BTCUSDT từ file mất 54 giây. Phần hôm nay qua REST, khoảng 8 giờ đầu ngày, mất khoảng 6 phút với 738 request.

## Trên dashboard

Menu **Lớp** có nhóm **Order Flow** ở cả trang chính lẫn full page:

```
☑ Order Flow  (cha, 3 trạng thái: tất cả / một phần / không)
   ☑ Tường thanh khoản
       ☑ Bid   ☑ Ask
       ☑ ACTIVE   ☑ PULLED (nghi spoof)   ☑ CONSUMED   ☐ FADED   ☐ UNKNOWN
       ☑ Nhãn trên trục giá
       Số tường mỗi phía [3]   Hệ số × median [wall_k]   Tồn tại tối thiểu [15] phút   Khoảng cách tối đa [3] %
   ☐ Heatmap thanh khoản         + chế độ Đầy đủ / Chỉ ô ≥ ngưỡng tường, slider độ tương phản
       ☐ Đường best bid/ask
       ☑ Tô vùng không có dữ liệu
   ☐ Bong bóng                   + ngưỡng: Tự động (p95) / Cố định + ô min_qty
       ☑ Mua (BUY)   ☑ Bán (SELL)
   ☐ CVD                         + neo: Vùng đang xem / Ngày UTC
   ☑ Volume Profile
       ☐ Cột volume profile
       ☑ Đường POC / VAH / VAL
   ☐ COB (sổ lệnh hiện tại)
```

- Mặc định theo preset (xem [Tường thanh khoản](#tường-thanh-khoản)): trang chính **Gọn**, full page **Order flow**.
- Tắt một lớp thì không gọi API của lớp đó, ngừng nhận qua SSE / polling và giải phóng dữ liệu. Bật lại thì tải ngay cho vùng đang xem. Pan / zoom tải lại sau 100ms, chỉ khi khoá yêu cầu đổi.
- Tắt CVD thì pane CVD ẩn và chart chính cao lên, giữ nguyên zoom. Tắt cả Volume Profile lẫn COB thì cột 120px bên phải ẩn.
- Cặp chưa bật order flow, hoặc collector chưa có dữ liệu, thì cả nhóm mờ, kèm tooltip. Đã có lệnh khớp mà chưa có sổ lệnh thì chỉ Heatmap và COB mờ ("Chưa có dữ liệu sổ lệnh").
- Trạng thái nhớ riêng từng trang (`bamcp.orderflow.layers.main` / `.full`), gồm checkbox, preset, bộ lọc tường, độ tương phản, chế độ và `min_qty` bong bóng theo cặp, neo CVD. Full page nhận `of=walls,wbid,wask,wact,wpul,wcon,wfad,wunk,wlbl,heatmap,hmw,bbo,gaps,bubbles,buy,sell,cvd,vp,vpbars,vplines,cob` (`hmw` = heatmap chế độ chỉ tường), `preset=` và `wmax=`, `wk=`, `wpm=`, `wdist=`. Nút "⤢ Mở full page" mang theo toàn bộ. Đổi checkbox ở full page thì URL cập nhật. Thứ tự ưu tiên: `of=` > `preset=` > localStorage > mặc định.
- Phím tắt ở full page: `W` tường, `H` heatmap, `B` bong bóng, `C` CVD, `V` volume profile, `O` COB.
- Live: SSE `/api/orderflow/stream` đẩy phần mới của các lớp đang bật mỗi `snapshot_interval_sec`. SSE lỗi thì chuyển sang polling 5 giây, 2 phút sau thử lại SSE. Review (ngày cũ) không mở stream.
- Heatmap nằm dưới nến, toạ độ lấy từ API của Lightweight Charts. Màu chuẩn hoá log theo percentile 99 của vùng đang xem, tính từ mức trung vị. Lưới chart ẩn khi heatmap bật. Vùng gap và vùng trước khi collector chạy tô xám sọc, kèm tooltip "Không có dữ liệu sổ lệnh".

Tài khoản view-only dùng được mọi checkbox và API order flow, vì không có gì nhạy cảm (không có vị thế, PnL). Trang `/admin/orderflow` vẫn chỉ vào được bằng phiên admin.

## Tường thanh khoản

<!-- TM - #LIQ-WALLS - Tường thanh khoản -->

Heatmap tô mọi lệnh chờ nên tường lớn và lệnh thường cùng màu nóng, và `get_liquidity_walls` chỉ xét 60 phút gần nhất. Wall tracker ghi lại **từng đợt tường** để dashboard vẽ thành thanh ngang đã lọc và Claude đọc được tường đã giữ, bị rút hay bị ăn trong cả TR.

### Wall tracker (trong `bamcp-orderflow`)

- Sau mỗi snapshot heatmap, sổ lệnh đã gom bucket đi vào tracker. Điều kiện tường **dùng lại đúng hàm của `get_liquidity_walls`**: `qty ≥ wall_k × median` các bucket cùng phía trong `depth_range_pct`, đứt tối đa 2 snapshot. Không có thuật toán thứ hai: `detect_walls` (theo cửa sổ) và tracker (tăng dần) cùng gọi `wall_median` và `wall_end_status` trong `orderflow_logic.py`.
- Ứng viên tồn tại ≥ `walls.min_store_persist_min` phút (10) thì thành **đợt tường**: một dòng `ACTIVE` trong `liquidity_walls`. Ngưỡng lưu thấp hơn ngưỡng hiển thị 15 phút để bộ lọc phía dashboard / tool tự chọn.
- Mỗi `walls.eval_interval_sec` (10 giây) ghi cập nhật dòng ACTIVE (`last_seen`, `qty_*`, `traded_at_level`, `touches`). Hết thoả điều kiện thì chờ đủ cửa sổ sau đó (30 giây, hoặc 150 giây nếu không giảm nhanh) và footprint tới mốc kết thúc rồi xếp **PULLED / CONSUMED / FADED** bằng cùng quy tắc của tool, ghi `ended_at`, `qty_before_drop`, `qty_after_drop`, `price_at_end` (mid lúc tường biến mất).
- `touches` = số lần giá (mid) vào cách bucket ≤ 1 bucket, đếm theo cạnh lên. `traded_at_level` = khối lượng khớp tại bucket ở phía ăn tường (bán chủ động vào tường bid, mua chủ động vào tường ask) trong cả đợt.
- Lỗ dữ liệu (mất kết nối, resync, restart: không có snapshot) ≤ `walls.gap_tolerance_sec` (90 giây): đợt nối tiếp, `had_gap = 1`. Dài hơn: đợt đang mở kết thúc `UNKNOWN` tại đầu lỗ, sau lỗ là đợt mới. Collector khởi động lại thì đóng mọi dòng ACTIVE có `last_seen` cũ hơn `gap_tolerance_sec` bằng `UNKNOWN`, dòng còn mới thì theo dõi tiếp.
- Tracker lỗi thì chỉ tắt tracker của cặp đó (ghi `last_error`), heatmap, bong bóng, footprint vẫn ghi bình thường. Bật lại khi đổi config.
- `id` là GUID tất định (uuid5 của cặp, phía, bucket, `first_seen`): tracker live và job dựng lại ghi đè lên cùng một dòng, không nhân đôi.

### Bảng `liquidity_walls`

`id` GUID, `symbol`, `side` (`BID` / `ASK`), `price` (biên dưới bucket), `bucket_size`, `first_seen`, `last_seen`, `ended_at` (epoch ms UTC), `status` (`ACTIVE` / `PULLED` / `CONSUMED` / `FADED` / `UNKNOWN`), `qty_first`, `qty_max`, `qty_max_ts`, `qty_last`, `qty_avg`, `ratio_max` (qty / median lớn nhất), `median_ref` (median lúc đạt `ratio_max`), `traded_at_level`, `touches`, `qty_before_drop`, `qty_after_drop`, `price_at_end`, `had_gap`, `updated_at`. Index `(symbol, first_seen)`, `(symbol, status)`, `(symbol, ended_at)`, `(symbol, updated_at)`. Giữ `retention.walls_days` (90) ngày, job dọn dữ liệu hằng ngày chỉ xoá đợt đã kết thúc.

### Cấu hình

```yaml
orderflow:
  retention: { ..., walls_days: 90 }
  walls:
    min_store_persist_min: 10
    eval_interval_sec: 10
    gap_tolerance_sec: 90
    score: { ref_persist_min: 15 }          # score = ratio_max × log2(1 + persisted_min / 15)
    display_defaults: { max_per_side: 3, min_persist_min: 15, max_distance_pct: 3 }
  symbols:
    - symbol: BTCUSDT
      walls_cluster_by_tf: { 5m: 1, 15m: 2, 1h: 5, 4h: 10, 1d: 20 }
```

`walls_cluster_by_tf` = số bucket gộp vùng theo khung chart, chọn theo độ rộng bucket so với giá: BTC $10 / ~74k và XAU 0.5 / ~3.9k cùng ~0.013% nên dùng chung `{1, 2, 5, 10, 20}`; ETH $1 / ~1.9k ~0.053% (rộng gấp 4 lần) nên dùng `{1, 1, 1, 2, 5}` để vùng có cùng độ rộng tương đối. Cặp chưa khai thì mặc định `{1, 2, 4, 8, 16}`. Tất cả sửa được ở **/admin/orderflow** (mục Tường thanh khoản và cột `walls_cluster_by_tf` của bảng cặp, nhập dạng `5m:1, 15m:2, ...`). Panel trạng thái có thêm số tường ACTIVE mỗi phía và lúc tracker ghi cuối.

### Dựng lại lịch sử

Tracker chỉ có từ lúc collector chạy bản này. Lịch sử trước đó dựng lại từ snapshot đã lưu (heatmap giữ `heatmap_days` = 14 ngày):

- Trang admin, mục **Dựng lại lịch sử tường**: chọn cặp, từ / đến (giờ VN, tối đa 15 ngày). Job chạy process riêng (`orderflow_walls.py --job`), tiến độ ở bảng job.
- Tay: `python orderflow_walls.py --symbol BTCUSDT --from "2026-11-15 00:00" --to "2026-11-21 00:00"` (UTC). Thêm `--compare` để không ghi, chỉ so với dòng đã lưu (cùng tập `side, price, status`, lệch `first_seen`).

Job chạy đúng tracker của collector trên `ob_snapshots` + `trade_footprint`, bắt đầu sớm hơn 30 phút để trạng thái đúng lúc vào khoảng, chạy tiếp qua mốc cuối tới khi mọi đợt bắt đầu trong khoảng đã kết thúc, rồi xoá và ghi lại các đợt có `first_seen` trong khoảng. Đợt collector đang theo dõi (ACTIVE, cập nhật trong `gap_tolerance_sec`) không bị đụng. Chạy lại bao nhiêu lần số dòng vẫn vậy. Dữ liệu cuối đã cũ hơn `gap_tolerance_sec` (collector dừng) thì đợt còn mở kết thúc `UNKNOWN`.

### Gộp vùng và xếp hạng (server)

Đợt **cùng phía** có giá cách nhau ≤ `cluster_buckets × bucket_size` và thời gian chồng nhau gộp thành **vùng**: `price_low` / `price_high`, `price` = trung bình có trọng số `qty_avg`, `qty_max` / `qty_avg` = tổng các thành phần cùng tồn tại, `first_seen` sớm nhất, `ended_at` muộn nhất (`null` nếu còn thành phần ACTIVE), `status` của thành phần `qty_max` lớn nhất, `members`. Xếp hạng: vùng ACTIVE (trong `max_distance_pct` quanh giá hiện tại) trước theo `score` giảm dần, sau đó các trạng thái còn lại theo `score`; mỗi phía lấy `max_per_side`.

`GET /api/orderflow/walls` (chung auth dashboard, viewer gọi được): `symbol`, `from`, `to` (epoch ms, bắt buộc), `price_min` / `price_max`, `tf` (15m), `cluster` (ghi đè), `min_ratio` (`wall_k`), `min_persist_min` (15), `max_per_side` (3, 0 = hết), `statuses` (`ACTIVE,PULLED,CONSUMED`), `max_distance_pct` (3). Trả `{symbol, from, to, tf, cluster_buckets, mid, coverage, walls: [...]}`. Đo trên DB test 960 đợt / 24h: dưới 300 ms, dưới 100 KB. SSE `/api/orderflow/stream` có thêm lớp `walls` (tham số tiền tố `w_`): đẩy bản đã gộp mỗi khi bảng đổi (đợt mới, đổi trạng thái, cập nhật ACTIVE mỗi 10 giây). Không có SSE thì polling 10 giây.

### Trên chart

- Lớp **Tường thanh khoản** đứng đầu nhóm Order Flow, bật mặc định cả hai trang. Đổi bộ lọc thì gọi lại API sau 300 ms yên lặng; tắt lớp thì không gọi API và không nhận phần `walls` qua SSE.
- Vẽ trên canvas order flow: **trên heatmap, dưới nến**, nhãn trên cùng. Mỗi vùng là thanh ngang từ `first_seen` tới `ended_at`, ACTIVE kéo tới mép phải. Vùng cao hơn 6px thì vẽ dải mờ 25% kèm đường ở `price`. Bid `#26a69a`, ask `#ef5350`. Dày 2–6px theo `ratio_max` trong `[min_ratio, 3 × min_ratio]`, đậm 0.35–0.9 theo thời gian tồn tại. ACTIVE nét liền; PULLED nét đứt, điểm kết thúc ✕; CONSUMED nét liền, điểm kết thúc ●; FADED nét chấm mờ; UNKNOWN nét chấm xám; có `had_gap` thì thêm "≈" ở đầu thanh.
- Nhãn trục giá chỉ cho tường ACTIVE: `BID 61,000 · 280 · 32'` (qty, phút tồn tại), nền màu theo phía. Rê chuột lên thanh: phía, khoảng giá, trạng thái, bắt đầu / kết thúc (giờ trình duyệt), qty max / TB / hiện tại, × median, khớp tại mức, số lần chạm, có gap không.
- **Heatmap** có chế độ `Đầy đủ | Chỉ ô ≥ ngưỡng tường`: chế độ sau chỉ tô ô có qty ≥ `wall_k × median` của cột cùng phía, tính trên dữ liệu đã tải, không gọi lại API.
- **Bong bóng**: ngưỡng mặc định **Tự động (p95)**, chỉ hiện bong bóng ≥ percentile 95 trong vùng đang xem; bán kính tối đa 10px (trang chính) / 16px (full page), mờ 0.55, viền 1px.
- **Nhãn kịch bản** (menu Lớp): `Chính | Tất cả | Ẩn`, mặc định Chính; kịch bản khác hiện nhãn khi rê chuột vào đường của nó. Nhãn nằm trọn trong vùng plot, không đè nhau.
- **Nhãn mức giá** (POC/VAH/VAL, creek/ice, tường bên phải; mức bias/HTF bên trái) đi qua một bảng chung: cách nhau tối thiểu 14px, tự dời lên / xuống (kèm vạch nối về đúng mức); hai mức cách nhau < 2px gộp một nhãn, ví dụ `Ice / VAL 57,750`.
- **Preset** ngay trên chart: `[Gọn] [Order flow] [Bookmap đầy đủ] [Tuỳ chỉnh]`. Đổi bất kỳ checkbox, chế độ heatmap / bong bóng hay dropdown nhãn kịch bản thì tự sang Tuỳ chỉnh. Preset chỉ điều khiển nhóm Order Flow và nhãn kịch bản; các lớp kế hoạch (TR, vùng setup, Entry/SL/TP…) giữ nguyên.

| Preset | Bật |
|---|---|
| Gọn (mặc định trang chính) | Tường (ACTIVE, PULLED, CONSUMED) + đường POC/VAH/VAL + nhãn kịch bản chính |
| Order flow (mặc định full page) | Gọn + bong bóng (p95) + CVD + cột volume profile + heatmap chế độ chỉ tường |
| Bookmap đầy đủ | Mọi lớp; heatmap chế độ Đầy đủ, đường best bid/ask, COB; nhãn mọi kịch bản |

Heatmap chế độ chỉ tường nằm trong preset Order flow để full page mặc định vẫn bật heatmap chỉ tường (yêu cầu heatmap mục 5.3 của ticket).

### Tài nguyên

Đo trên máy dev Windows, collector chạy thật BTCUSDT, ETHUSDT, XAUUSDT futures, hai process cùng lúc (bản cũ và bản có tracker), 27 phút:

| | CPU | RAM (working set) |
|---|---|---|
| Collector cũ | 5.11% một core | 58.6 MB (đỉnh 69.1 MB) |
| Collector có tracker | 5.30% một core | 60.9 MB (đỉnh 71.8 MB) |

Chênh lệch +0.19% một core và +2.3 MB cho cả 3 cặp (lúc đo có thêm test suite chạy song song, hai process chịu như nhau). Chạy tiếp tới 40 phút không có lỗi nào. Riêng tracker: 0.14 ms (BTC) / 0.34 ms (XAU) mỗi snapshot khi chạy lại 5 giờ dữ liệu thật, tức ~0.02% một core với snapshot 2 giây. Giới hạn ticket: < 5% CPU một core, < 30 MB RAM mỗi cặp. Chưa đo 24 giờ trên VPS.

## Tool MCP

| Tool | Việc |
|---|---|
| `get_orderflow_summary` | N phút gần nhất: buy / sell vol, delta, CVD đầu và cuối kỳ (neo ngày UTC), bong bóng mỗi phía, imbalance ±0.5% và ±1%, top 3 tường mỗi phía |
| `get_liquidity_walls` | Tường thanh khoản: `ACTIVE` / `PULLED` (dấu hiệu spoof) / `CONSUMED` / `FADED`. Gọi mặc định tính từ snapshot gần nhất (`source: "live"`); có `from_time` thì đọc lịch sử đợt tường (`source: "history"`), xem [Tường thanh khoản](#tường-thanh-khoản) |
| `get_cvd` | Chuỗi CVD kèm nhận xét phân kỳ đơn giản |
| `get_volume_profile` | POC, VAH, VAL (value area 70%), top 3 HVN và LVN |
| `get_absorption_events` | Sự kiện hấp thụ `BULLISH_ABSORPTION` / `BEARISH_ABSORPTION` và `outcome_15m`. Cần có sổ lệnh |
| `get_orderbook_snapshot` | Sổ lệnh đã gom bucket tại thời điểm gần `ts` nhất |
| `backfill_orderflow` | Chạy backfill nền, trả job id |
| `get_orderflow_status` | Trạng thái collector từng cặp, dung lượng DB, job backfill gần đây |

Mọi tool trả `symbol`, `from`, `to` (ISO UTC) và `data_coverage` (gap, phần đầu / cuối chưa có dữ liệu). Giá làm tròn theo bucket. `from_time` / `to_time` nhận `YYYY-MM-DD HH:MM` giờ VN như các tool khác, ISO hoặc epoch ms. Quy trình phân tích, scheduled task bias và entry-alert M5 **chưa** dùng các tool này. Việc tích hợp để ticket sau.

## Kiểm tra trên dữ liệu thật

`tests/check_orderflow_live.py` đối chiếu dữ liệu đã thu với Binance. Script gọi mạng nên pytest không tự chạy:

```powershell
.venv\Scripts\python tests\check_orderflow_live.py --symbol BTCUSDT --day 2026-11-12 --collector-from "2026-11-14 04" --collector-hours 3
```

Script kiểm bốn việc: tổng một ngày so với file aggTrades, tổng theo giờ so với volume và taker buy của kline H1, POC / VAH / VAL so với cách tính độc lập từ lệnh thô, và các giờ collector tự ghi.

Lưu ý khi đọc kết quả: kline có cả giao dịch quỹ bảo hiểm / ADL, aggTrade thì không. Một aggTrade có thể gồm các lệnh vắt qua mốc giờ nhưng chỉ mang một thời điểm. Vì vậy tổng ngày khớp tuyệt đối với file, còn từng giờ có thể lệch vài chục BTC ở giờ có một lệnh lớn đúng mốc. Ví dụ 11:00 / 12:00 ngày 2026-11-12 lệch ±55.8 BTC (±0.6%), hai giờ bù trừ nhau. Kiểm tính liên tục của collector chính xác nhất bằng cách so với REST aggTrades cùng giờ.

## Bảng dữ liệu (`orderflow.db`)

Khoá chính GUID, `ts` là epoch ms UTC.

| Bảng | Nội dung |
|---|---|
| `ob_snapshots` | Snapshot heatmap: `mid`, `best_bid`, `best_ask`, `bucket_size`, `base_price`, `n_buckets`, `bids` / `asks` (float32 nén zlib) |
| `ob_snapshots_agg` | Trung bình gộp sẵn theo `res_sec` 10 / 60 / 300, kèm `n_snapshots` |
| `liquidity_walls` | Đợt tường thanh khoản do wall tracker / job dựng lại ghi, xem [Tường thanh khoản](#bảng-liquidity_walls) |
| `trade_footprint` | `buy_vol`, `sell_vol`, `buy_cnt`, `sell_cnt` theo `(symbol, res_sec, ts, price_bucket)` |
| `big_trades` | Bong bóng: `price` (VWAP), `qty`, `side`, `n_trades`, `first_agg_id`, `last_agg_id` |
| `orderflow_gaps` | `kind` = `depth` (mất sổ lệnh), `trades` (thiếu lệnh khớp), `conn` (nối lại aggTrade, đã lấy bù đủ) |
| `orderflow_status` | Heartbeat từng cặp: kết nối, event cuối, snapshot cuối, `last_agg_id`, số mức giá, resync hôm nay |
| `orderflow_jobs` | Job backfill và tiến độ |
