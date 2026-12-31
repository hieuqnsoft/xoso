# Tự động thông báo kết quả xổ số Việt Nam qua Zalo Bot

Dự án sử dụng **Python 3.12** (chỉ dùng thư viện chuẩn) kết hợp **GitHub Actions** để tự động lấy kết quả xổ số **Miền Trung (XSMT)** và **Miền Bắc (XSMB)** từ nguồn RSS — lọc đúng **1 đài mở thưởng theo thứ trong tuần** và đúng **ngày hôm nay (giờ Việt Nam UTC+7)**, lưu cache chống gửi trùng vào `data/*.json` và gửi thông báo qua **Zalo Bot API**.

## Cấu trúc dự án

```text
.
├── .github/workflows/lottery.yml
├── config/
│   ├── xsmb_schedule.json
│   └── xsmt_schedule.json
├── data/
│   ├── xsmb.json
│   └── xsmt.json
├── scripts/
│   └── fetch_lottery.py
└── README.md
```

## 1. Cấu hình GitHub Secrets

Vào **Settings → Secrets and variables → Actions → New repository secret** và thêm các biến sau:

| Tên Secret | Bắt buộc | Mô tả |
| --- | --- | --- |
| `ZALO_BOT_TOKEN` | Có | Token của Zalo Bot |
| `ZALO_CHAT_ID` | Có | ID cuộc trò chuyện (cá nhân hoặc nhóm) nhận thông báo |
| `RSS_URL_XSMT` | Không | Đường dẫn RSS kết quả XSMT (Miền Trung) |
| `RSS_URL_XSMB` | Không | Đường dẫn RSS kết quả XSMB (Miền Bắc) |

> **Lưu ý:** Bạn có thể bỏ trống bất kỳ biến `RSS_URL_*` nào nếu không muốn theo dõi miền đó. Script sẽ tự động ghi log cảnh báo nhẹ và bỏ qua miền đó mà không làm lỗi toàn bộ job.

## 2. Lịch chạy tự động và đài theo thứ trong tuần

GitHub Actions dùng múi giờ **UTC**. Workflow đã cấu hình sẵn lịch chạy tương ứng với giờ Việt Nam (**UTC+7**):

| Cron (UTC) | Giờ UTC | Giờ Việt Nam (UTC+7) | Miền được chạy (`--regions`) |
| --- | --- | --- | --- |
| `45 10 * * *` | 10:45 | 17:45 | `xsmt` (lọc đúng 1 đài hôm nay) |
| `40 11 * * *` | 11:40 | 18:40 | `xsmb` (lọc đúng đài hôm nay) |

### Lịch đài mặc định theo thứ (giờ Việt Nam UTC+7)

| Thứ | Key | XSMT (`config/xsmt_schedule.json`) | XSMB (`config/xsmb_schedule.json`) |
| --- | --- | --- | --- |
| Thứ 2 | `mon` | Thừa Thiên Huế | Hà Nội |
| Thứ 3 | `tue` | Đắk Lắk | Quảng Ninh |
| Thứ 4 | `wed` | Đà Nẵng | Bắc Ninh |
| Thứ 5 | `thu` | **Bình Định** | **Hà Nội** |
| Thứ 6 | `fri` | Gia Lai | Hải Phòng |
| Thứ 7 | `sat` | Đà Nẵng | Nam Định |
| Chủ Nhật | `sun` | Khánh Hòa | Thái Bình |

- Bạn có thể đổi tên đài bất kỳ thứ nào bằng cách chỉnh trực tiếp `config/xsmt_schedule.json` hoặc `config/xsmb_schedule.json`.
- Khi chạy tự động, script chỉ gửi kết quả khớp **đúng ngày hôm nay (giờ VN)** và **đúng đài của thứ hôm nay**. Nếu RSS chưa kịp cập nhật (vẫn đang hiện kết quả ngày hôm trước), script sẽ tự bỏ qua và không gửi nhầm.

## 3. Cách chạy thử thủ công (`workflow_dispatch`)

1. Mở tab **Actions** trên repository GitHub.
2. Chọn workflow **Daily Lottery Check** ở cột bên trái.
3. Nhấn nút **Run workflow**.
4. Chọn:
   - **`region`**: `all` (cả XSMT & XSMB), `xsmt`, hoặc `xsmb`.
   - **`province`** *(tùy chọn)*: nhập tên 1 đài cụ thể (vd: `Bình Định` hoặc `Hà Nội`) nếu muốn test thủ công, hoặc để trống để tự chọn theo thứ hôm nay (giờ VN).
5. Nhấn **Run workflow** để bắt đầu kiểm tra và theo dõi log.

### Chạy thử tại máy cục bộ (tùy chọn)

```bash
export ZALO_BOT_TOKEN="your_bot_token"
export ZALO_CHAT_ID="your_chat_id"
export RSS_URL_XSMT="https://example.com/xsmt.rss"
export RSS_URL_XSMB="https://example.com/xsmb.rss"

# Tự động lọc đài hôm nay theo giờ Việt Nam cho cả 2 miền
python3 scripts/fetch_lottery.py --regions all

# Ép test riêng một đài cụ thể
python3 scripts/fetch_lottery.py --regions xsmt --province "Bình Định"
python3 scripts/fetch_lottery.py --regions xsmb --province "Hà Nội"

# Hoặc dùng biến môi trường REGION
REGION=xsmb python3 scripts/fetch_lottery.py
```

## 4. Hướng dẫn lấy `ZALO_CHAT_ID` bằng `getUpdates`

1. **Nếu bot đang bật webhook, cần xóa webhook trước** (vì `getUpdates` không hoạt động khi webhook đang được thiết lập):
   ```bash
   curl -X POST "https://bot-api.zaloplatforms.com/bot<ZALO_BOT_TOKEN>/deleteWebhook"
   ```
2. Nhắn một tin nhắn bất kỳ cho Zalo Bot (hoặc trong nhóm có bot).
3. Gọi API `getUpdates` để lấy `chat_id`:
   ```bash
   curl -X POST "https://bot-api.zaloplatforms.com/bot<ZALO_BOT_TOKEN>/getUpdates" \
     -H "Content-Type: application/json" \
     -d '{"timeout": 30}'
   ```
4. Tìm trường `chat.id` trong JSON trả về và lưu giá trị đó vào GitHub Secret `ZALO_CHAT_ID`.
