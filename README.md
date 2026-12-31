# Tự động thông báo kết quả xổ số Việt Nam qua Zalo Bot

Dự án sử dụng **Python 3.12** (chỉ dùng thư viện chuẩn) kết hợp **GitHub Actions** để tự động lấy kết quả xổ số Việt Nam theo từng miền từ nguồn RSS, lưu cache chống gửi trùng vào `data/*.json` và gửi thông báo qua **Zalo Bot API**.

## Cấu trúc dự án

```text
.
├── .github/workflows/lottery.yml
├── data/
│   ├── xsmb.json
│   ├── xsmn.json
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
| `RSS_URL_XSMN` | Không | Đường dẫn RSS kết quả XSMN (Miền Nam) |
| `RSS_URL_XSMT` | Không | Đường dẫn RSS kết quả XSMT (Miền Trung) |
| `RSS_URL_XSMB` | Không | Đường dẫn RSS kết quả XSMB (Miền Bắc) |

> **Lưu ý:** Bạn có thể bỏ trống bất kỳ biến `RSS_URL_*` nào nếu không muốn theo dõi miền đó. Script sẽ tự động ghi log cảnh báo nhẹ và bỏ qua miền đó mà không làm lỗi toàn bộ job.

## 2. Lịch chạy tự động (UTC vs Giờ Việt Nam)

GitHub Actions dùng múi giờ **UTC**. Workflow đã cấu hình sẵn lịch chạy tương ứng với giờ Việt Nam (**UTC+7**):

| Cron (UTC) | Giờ UTC | Giờ Việt Nam (UTC+7) | Miền được chạy (`--regions`) |
| --- | --- | --- | --- |
| `45 9 * * *` | 09:45 | 16:45 | `xsmn` |
| `45 10 * * *` | 10:45 | 17:45 | `xsmt` |
| `40 11 * * *` | 11:40 | 18:40 | `xsmb` |

## 3. Cách chạy thử thủ công (`workflow_dispatch`)

1. Mở tab **Actions** trên repository GitHub.
2. Chọn workflow **Daily Lottery Check** ở cột bên trái.
3. Nhấn nút **Run workflow**.
4. Ở mục **Chọn miền cần kiểm tra kết quả xổ số (`region`)**, chọn một trong các tùy chọn:
   - `all`: chạy cả 3 miền (`xsmn`, `xsmt`, `xsmb`)
   - `xsmn`: chỉ chạy Miền Nam
   - `xsmt`: chỉ chạy Miền Trung
   - `xsmb`: chỉ chạy Miền Bắc
   - `xsmn,xsmt`: chạy gộp Miền Nam và Miền Trung
5. Nhấn **Run workflow** để bắt đầu kiểm tra và theo dõi log.

### Chạy thử tại máy cục bộ (tùy chọn)

```bash
export ZALO_BOT_TOKEN="your_bot_token"
export ZALO_CHAT_ID="your_chat_id"
export RSS_URL_XSMN="https://example.com/xsmn.rss"

# Dùng tham số CLI (--regions hoặc --region)
python3 scripts/fetch_lottery.py --regions xsmn,xsmt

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
