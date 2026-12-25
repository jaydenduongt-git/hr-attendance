# PMK Chấm Công — Tài Liệu Nghiệp Vụ (BRD), Tổng Hợp Các Bản Sửa Lỗi & Hướng Dẫn HR Duyệt Tab `Reviewed`

> **Ngày cập nhật:** `2026-12-25` · **Kho mã nguồn:** `hr-attendance` (`main` @ `80c0af8`)  
> **Số liệu thực tế đã đối chiếu (`FINAL` 2026-12-01..2026-12-20):** `1.360` dòng chi tiết · **`9.169,98 giờ` (`550.199 phút`)** · `BR-00.1 FAIL = 0` · `BR-00.2 FAIL = 1` · Kỳ `2026-11` vẫn ở trạng thái `LOCKED` (`1.800` dòng, không bị ảnh hưởng).  
> **Báo cáo Excel mới nhất:**
> - `~/Documents/pmk_exports/attendance_payroll_2026-12-01_2026-12-20.xlsx`
> - `~/Documents/pmk_exports/hr_discrepancy_report_2026-12_v9.xlsx`

---

## 1. Tổng Hợp Toàn Bộ 14 Bản Sửa Lỗi Đã Triển Khai

| # | Commit | Vấn đề trước khi sửa | Giải pháp đã triển khai | Kết quả thực tế đã kiểm chứng |
|---:|---|---|---|---|
| 1 | `417b273` | 2 ca liền kề (`Giờ ra ca 1 = Giờ vào ca 2`) bị rớt lần chấm tại mốc giao ca | Gom lần chấm xuyên suốt cặp 2 ca liền kề trong ngày và giữ nguyên cờ `4 Punches` | Khôi phục 20/20 cặp ca tháng 12 (`+75,17 giờ`) |
| 2 | `8661f23` | Chưa có cơ chế trừ cứng 60 phút nghỉ trưa cho 2 ca liền kề và thiếu truy vết quy tắc | Bổ sung `BR-01..BR-03` (`dbo.tbl_AttendanceRuleTrace` + `vw_AttendanceRuleTraceCurrent`), trừ cứng **60 phút** cho cặp 2 ca liền kề và thêm tab `Rule Trace` trong Excel | Ghi nhận `5.724+` dòng truy vết mỗi lần chạy |
| 3 | `4f064bb` | Nhân viên làm 2 ca có khoảng nghỉ giữa ca nhưng chỉ chấm 2 lần đầu/cuối bị tính `0 phút` | Gom cặp 2 ca có khoảng nghỉ (`0 < gap <= 120p`, chỉ khi có đúng `2` lần chấm ngoài cùng) + thêm cảnh báo **`BR-00.1`** (`có >= 2 lần chấm nhưng 0 phút lương`) | `PMK00184` ngày `03/12`: `0p → 660p` |
| 4 | `46332db` | Đánh dấu `Ca Phát Sinh = 1` trên dòng ca chính nhưng hệ thống chưa tự động cộng ca phát sinh | Thêm cột `extraShiftFlag` (`009_extra_shift_flag.sql`) + **Bước 2c** tự động ghép cặp các lần chấm dư (`30–960 phút`) thành `PHAT_SINH_AUTO_HHMM` | `PMK00087` `04/12 +121p`, `05/12 +180p`, `12/12 +183p`; `PMK00012` `17/12 +90p`, `19/12 +91p` |
| 5 | `540c1d2` | Nhân viên làm xuyên trưa trên 2 ca có khoảng nghỉ (chỉ 2 lần chấm) vẫn bị mất 1 tiếng nghỉ | Bổ sung **`BR-01.3`** (nối ca xuyên trưa): cặp 2 ca có khoảng nghỉ + đúng `2` lần chấm + **`Ca 1 Về Trễ = 1` VÀ `Ca 2 Vào Sớm = 1`** thì nối liền, **không trừ 1 tiếng** | `PMK00184` ngày `03/12`: `660p → 720p (12,0 giờ)` |
| 6 | `cf67655` | So sánh giờ ra theo kiểu `TIME` (không có ngày) nên ca tối bị nuốt sang lần chấm rạng sáng hôm sau | Đổi sang so sánh đầy đủ ngày giờ **`DATETIME`** (`c2_dt > ShiftEndDT`, `c4_dt > ShiftEndDT`) | `PMK00087` ngày `20/12`: `926p → 629p` (chặn đúng `22:00`); `PMK00004` ngày `17/12`: `300p → 214p` |
| 7 | `282ff49` | Ca chồng lấn (vd: `04:30–13:00` và `09:00–17:00`) bị tính `0 phút`, không muốn thêm mã ca mới vào `CaLamViecNew` | **Option B:** Cho phép dòng `PHAT_SINH_*` duyệt tay (loại trừ `PHAT_SINH_AUTO_*`) ghép với 1 ca chính liền kề (`gap = 0`, `Vào Sớm = 0, Về Trễ = 0`) và trừ nghỉ 60p theo `BR-01` | `PMK00182` ngày `17/12` & `18/12`: `0p → 690p (11,5 giờ)` mỗi ngày; không ảnh hưởng dòng nào khác |
| 8 | `b2af57d` | Ca tài xế (`%TX%`) luôn bị ép `Vào Sớm = 1, Về Trễ = 1` khi đồng bộ và được cộng sàn 10 giờ kể cả khi chỉ chấm 2 lần | Bỏ ép cờ `1/1` cho `_TX_` trong `ingestReviewedToMssql.py` (dùng đúng giá trị HR nhập trên Sheet); sàn `600p` chỉ áp dụng khi **`>= 4` lần chấm gốc** (giữ nguyên `PMK00018` & `PMK00062`) | Ngày 2 lần chấm: `600p → 327p`; `PMK00018` (`11.400p`) & `PMK00062` (`10.200p`) giữ nguyên |
| 9 | `9cf6850` | Khi `expectedPunches = 2` và có `> 2` lần chấm, ca chính nuốt luôn giờ vào của `Ca Phát Sinh` nếu cách giờ kết thúc ca chính `<= 120p` | Khi `Cho Phép Về Trễ = 0` (hoặc lần chấm cuối `>= ShiftEndDT + 120p`), luôn chọn lần chấm **gần giờ kết thúc ca nhất** để giữ lại cặp chấm dư cho `Ca Phát Sinh` | `PMK00005` ngày `19/12`: `540p → 720p` (`CN1_KH_CA1 540p + PHAT_SINH_AUTO_1400 180p`) |
| 10 | `09a9aad` | Ca đơn 4 lần chấm (`expectedPunches = 4`) vẫn tính thông trưa `clock1 → clock4` do dòng cũ `0 AS p2_a` | Tách thành 2 khoảng thực tế `[clock1 → clock2]` và `[clock3 → clock4]` (trừ đúng giờ nghỉ thực tế) | `PMK00050` `07/12`: `536p → 476p`; `121` dòng giảm tổng `-8.311p (-138,52 giờ)` |
| 11 | `4c05de8` | Double-tap (2 lần chấm sát nhau `<= 15p`) làm lệch vị trí `clock1..clock4` (tính nhầm giờ nghỉ trưa) | Gộp trùng không phá dữ liệu gốc (`15p = 900s`, chỉ kích hoạt khi còn đúng `4` cụm; ngoài: gần giờ ca, giữa: sớm OUT/muộn IN) + ghi log `BR-00.2` | `PMK00014` `16/12`: `82p → 725p`; `PMK00036` `14/12`: `2p → 598p` |
| 12 | `6eb7991` | Đảo thứ tự `clock2Adj < clock1Adj` do chặn giờ vào ca ngày (`08:00→09:00` vs `08:55`) kích hoạt nhầm `+24h` | Chỉ cộng `+86400s` khi `clock2 < clock1` (raw thực sự qua nửa đêm) trên ca đêm; thêm cảnh báo `> 16h (960p)` vào `BR-00.1` | `PMK00165` `19/12`: `1.495p (24,92h) → 59p` |
| 13 | `3f9fdb3` | `db4` chỉ chạy khi đúng `4` cụm (5 cụm bị rớt mất giờ ra thứ 5), `exp=2` và `exp=4` dùng logic chọn giờ không đồng nhất, `clock1Adj` so sánh `TIME`-only, `p1_r`/`p2_r` thiếu guard rollover | Hợp nhất **Option C** gộp trùng `15p (900s)` theo cờ `Vào Sớm` / `Về Trễ` cho cả `exp=2` và `exp=4` (kèm bộ lọc punch rời trước ca); đổi `clock1Adj` sang `DATETIME` (`f.c1_dt < f.ShiftStartDT`); bổ sung guard rollover cho `p1_r`/`p2_r`; cập nhật mô tả `BR-00.2` | `PMK00165` `19/12`: `59p → 481p (8,02h, 4 Punches)` khớp HR `8,0h`; `PMK00014` `16/12`: `725p → 726p`; `BR-00.2 FAIL`: `2 → 1` |
| 14 | `80c0af8` | Ngoại lệ `+120p` trên ca 2 lần chấm có thể ghi đè cụm giờ ra của Option C; cụm giờ ra khi `Về Trễ = 0` có thể nhảy xa tới `+5h` sau giờ kết thúc ca | Bỏ ngoại lệ `+120p` cho `db4.hasUni=1 AND expectedPunches=2` (luôn dùng `db4.db4_dt`); giới hạn cụm giờ ra khi `allowCheckOutLate=0` ở mức `<= 60p` sau `ShiftEndDT` (`allowCheckOutLate=1` giữ nguyên toàn cửa sổ) | Tổng tháng không đổi (`550.199p`); cắt đúng 2 punch lạc `> 60p` ở `PMK00146` `09/12` (`13:00:15 → 09:40:34`) và `11/12` (`12:55:31 → 09:01:06`) |

---

## 2. Tài Liệu Yêu Cầu Nghiệp Vụ (BRD)

| Mã Quy Tắc | Tên Quy Tắc | Điều Kiện Kích Hoạt | Cách Tính Lương |
|---|---|---|---|
| **`BR-00.1`** | Cảnh báo chấm công bất thường (`0p` hoặc `> 16h`) | Có `>= 2` lần chấm gốc và `finalMinutes = 0`, **hoặc** `finalMinutes > 960` (trừ `AUTO_10H`) | Báo `FAIL` — HR bắt buộc kiểm tra trước khi chốt lương |
| **`BR-00.2`** | Gộp trùng punch thông minh (`15p = 900s`) | Ca thường dư punch (`TotalPunches > expectedPunches`) | Cụm IN = cụm cuối `<= ShiftStartDT` (`c_min` nếu `Vào Sớm=1`, gần `ShiftStartDT` nếu `=0`); cụm OUT = cụm đầu `>= ShiftEndDT` (`<= 60p` nếu `Về Trễ=0`, `c_max` nếu `Về Trễ=1`); giữ lọc punch rời trước ca; ca 4 lần chấm chỉ ghép giữa khi đúng `2` cụm giữa (ngược lại giữ IN/OUT và báo `FAIL`/`Excess Punches`) |
| **`BR-01.1`** | Hai ca liền kề | 2 ca không phải AUTO có `gap = 0` (`Giờ ra ca 1 = Giờ vào ca 2`) | Gom lần chấm xuyên suốt 2 ca, giữ nguyên cờ `4 Punches` |
| **`BR-01.2`** | Trừ cứng 60 phút nghỉ | `BR-01.1 = PASS`, không phải `AUTO_10H`, không phải `_TX_`, tổng giờ không-AUTO `>= 60p` | Trừ **60 phút đúng 1 lần** vào ca chính dài nhất (trước khi tách OT sau `480p`) |
| **`BR-01.3`** | Làm xuyên trưa (nối ca) | 2 ca có khoảng nghỉ (`0 < gap <= 120p`), **đúng `2` lần chấm ngoài cùng**, **`Ca 1 Về Trễ = 1` VÀ `Ca 2 Vào Sớm = 1`** | Nối liền 2 ca thành một mạch, **không trừ 1 tiếng**. Nếu thực tế có `4` lần chấm nghỉ trưa thì **giờ chấm thực tế luôn thắng** |
| **`BR-02.1–02.3`** | Truy vết 2 ca | Các ngày có cặp 2 ca | Lưu đầy đủ `beforeMinutes`, `deltaMinutes` (`-60` hoặc `0`), `afterMinutes` và công thức trong tab `Rule Trace` |
| **`BR-03.1`** | Ca phát sinh (`Ca Phát Sinh`) | `Ca Phát Sinh = 1` trên dòng ca chính (tự động) **hoặc** dòng duyệt tay `PHAT_SINH_HHMM` | Tự động ghép cặp lần chấm dư (`30–960p`) thành `PHAT_SINH_AUTO_HHMM`. Dòng duyệt tay luôn ưu tiên hơn tự động. Chỉ `PHAT_SINH_*` duyệt tay liền kề mới tham gia `BR-01` |
| **`TX-10H`** | Sàn 10 giờ cho Tài xế (`%TX%`) | Ngày có ca chứa `TX` (trừ `PMK00018`, `PMK00062`) | **`>= 4` lần chấm gốc:** tối thiểu `600p` (nếu `> 600p` giữ thực tế; phần bù cộng vào giờ Ngày, OT tính sau `480p`). **`1–3` lần chấm:** tính giờ thực tế, **không** bù `600p`. **`0` lần chấm:** `0p`. Miễn trừ nghỉ 60p `BR-01` |
| **`AUTO_10H`** | Tài xế đặc biệt cố định 10h | `PMK00018`, `PMK00062` | Giữ nguyên: cố định **`600p`** (giờ Ngày) cho mọi ngày có chấm công |
| **`CLAMP-DT`** | Chặn giờ vào/ra theo ngày giờ thực tế | Mọi ca thường có `clock1Adj` / `clock2Adj` / `clock4Adj` | So sánh đầy đủ `DATETIME` (`c1_dt < ShiftStartDT`, `c2_dt > ShiftEndDT`, `c4_dt > ShiftEndDT`). Ca dư punch dùng cụm thống nhất Option C (`900s`, không còn ngoại lệ `+120p` cho `exp=2`, `Về Trễ=0` chỉ lấy cụm OUT `<= 60p` sau `ShiftEndDT`) |

---

## 3. Hướng Dẫn HR Khi Duyệt Dữ Liệu Trên Tab `Reviewed`

### 3.1 Ý nghĩa từng cột quan trọng

| Tên Cột Trên Sheet | Ý Nghĩa | Lưu Ý Bắt Buộc |
|---|---|---|
| `Mã Nhân Viên` | Mã NV (`PMKxxxxx` / `FMxxxxx`) | Không để trống, không để dư khoảng trắng cuối |
| `Ngày Làm Việc` | Ngày làm việc (`YYYY-MM-DD`) | Ghi đúng ngày bắt đầu ca |
| `Ca Làm Việc` | Mã ca trong `CaLamViecNew` **hoặc** `PHAT_SINH_HHMM` | **Bắt buộc nhập.** Để trống = bị đẩy sang `Sync Errors` và tính **`0 phút`** (vd: `PMK00087` ngày `05/12` & `21/12`) |
| `Giờ Bắt Đầu Vào` / `Giờ Kết Thúc Ca` | Giờ vào / giờ ra | Với ca thường: hệ thống đọc giờ từ `CaLamViecNew`. Với **`PHAT_SINH_HHMM`**: **bắt buộc nhập đúng** giờ bắt đầu / giờ kết thúc (không nhập ngược 2 cột) |
| `Cho Phép Vào Sớm` | Cho phép tính vào sớm (`1` / `0`) | **Hệ thống đọc trực tiếp từ Sheet** — áp dụng cho **cả tài xế `%TX%`** |
| `Cho Phép Về Trễ` | Cho phép tính về trễ (`1` / `0`) | **Hệ thống đọc trực tiếp từ Sheet.** Nếu `= 0`, giờ ra bị chặn ở giờ kết thúc ca và các lần chấm sau đó được để dành cho `Ca Phát Sinh` |
| `Ca Phát Sinh` | Cờ ca phát sinh (`1` / `0`) | Chọn **1 trong 2**: tick `1` trên dòng ca chính (tự ghép) **hoặc** tạo dòng `PHAT_SINH_HHMM` riêng — **không dùng đồng thời** cho cùng 1 cặp chấm công |
| `Ghi Chú` | Ghi chú duyệt | Ghi rõ lý do (vd: `Làm xuyên trưa`, `Phát sinh 19:00–22:00`) |

### 3.2 Bảng hướng dẫn nhập theo từng tình huống thực tế

| Tình Huống | Cách HR Nhập Trên Tab `Reviewed` | Kết Quả Hệ Thống Tính |
|---|---|---|
| **1 ca bình thường** | 1 dòng mã ca hợp lệ; đặt `Vào Sớm` / `Về Trễ` đúng thực tế (`1` chỉ khi duyệt OT) | Giờ chấm thực tế (bị chặn theo ca nếu cờ `= 0`) |
| **2 ca liền kề** (vd: `11:00–18:00` + `18:00–22:00`) | 2 dòng giao nhau đúng mốc `18:00`, `Vào Sớm = 0`, `Về Trễ = 0` | `Tổng giờ - 60p` nghỉ (`BR-01`) |
| **2 ca có nghỉ trưa** (vd: `03:00–11:00` + `12:00–15:00`) | 2 dòng, `Ca 1 Về Trễ = 0` và `Ca 2 Vào Sớm = 0` | `480 + 180 = 660p (11,0 giờ)` |
| **2 ca có khoảng nghỉ nhưng LÀM XUYÊN TRƯA (2 lần chấm)** | 2 dòng, **`Ca 1 Về Trễ = 1` VÀ `Ca 2 Vào Sớm = 1`** (`BR-01.3`) | **`720p (12,0 giờ)`** — không trừ 1 tiếng *(nếu có 4 lần chấm nghỉ trưa thực tế thì hệ thống ưu tiên giờ chấm)* |
| **Ca chính + phát sinh sau giờ làm** (vd: `03:00–12:00` + `14:00–17:00`) | 1 dòng ca chính với `Về Trễ = 0` và **`Ca Phát Sinh = 1`** | `540 + 180 (PHAT_SINH_AUTO_1400) = 720p (12,0 giờ)` |
| **Ca chồng lấn nhưng phần sau là phát sinh** (vd: `PMK00182` `04:30–13:00` + `13:00–17:00`) | Dòng 1: `CN3_XLDH_CA1` (`04:30–13:00`, `0/0`). Dòng 2: **`PHAT_SINH_1300`** (`13:00–17:00`, `0/0`, `Ca Phát Sinh = 1`) | **`510 + 240 - 60 = 690p (11,5 giờ)`** |
| **Tài xế (`%TX%`)** | Chủ động nhập `Vào Sớm` / `Về Trễ` (`1` nếu duyệt giờ ngoài ca). **Không** tự gõ số `600` | `>= 4` lần chấm → tối thiểu `600p` (giữ thực tế nếu cao hơn). `2` lần chấm → tính đúng giờ thực tế |
| **Tài xế đặc biệt (`PMK00018`, `PMK00062`)** | Giữ nguyên | Cố định `600p` cho mọi ngày có chấm công |

### 3.3 Checklist bắt buộc trước khi chốt lương mỗi kỳ
1. **Xử lý sạch tab `Sync Errors`:** Mọi dòng báo `Thiếu Mã Ca Làm Việc` hoặc sai mã ca đều sẽ bị tính `0 phút` cho tới khi HR sửa.
2. **Xử lý sạch cảnh báo `BR-00.1`:** Mở tab **`Rule Trace`** trong file Excel báo cáo, lọc `ruleId = BR-00.1` và `status = FAIL` (nhân viên có chấm công nhưng `0 phút` lương — thường do trùng ca).
3. **Không để 2 ca chính chồng lấn giờ** trong cùng 1 ngày (vd: `04:30–13:00` + `09:00–17:00`). Hãy đổi phần sau thành dòng `PHAT_SINH_HHMM` không chồng lấn.
4. **Không tick theo thói quen `Ca 1 Về Trễ = 1` + `Ca 2 Vào Sớm = 1`** trên 2 ca có khoảng nghỉ, vì tổ hợp này có nghĩa riêng là **"làm xuyên trưa, không trừ 1 tiếng"**.
5. **Kiểm tra kỹ cờ `Vào Sớm` / `Về Trễ` cho tài xế `%TX%`:** Nếu muốn tính thêm giờ đến sớm / về trễ vượt `600p`, HR phải chủ động nhập `1` trên Sheet.
6. **Đồng bộ → Chạy lại `FINAL` → Xuất lại Excel → Đối chiếu sai lệch:** Luôn kiểm tra tab `Rule Trace` khi giải trình mọi con số lệch.

---

## 4. Các Mục Dữ Liệu Còn Mở Cần HR Xử Lý (Tháng 12/2026)

| Mã NV | Ngày | Hiện trạng | Việc cần HR xử lý |
|---|---|---|---|
| `PMK00087` | `2026-12-21` | Dòng `3166` thiếu mã ca (`Sync Errors` dòng `19`) | Điền `Ca Làm Việc` |
| `PMK00087` | `2026-12-05` | SQL tính `12,00 giờ` (`540 + 180`), Excel HR đang ghi `9,0 giờ` | Cập nhật Excel HR nếu duyệt ca phát sinh `19:00–22:00` |
| `PMK00155` | `2026-12-17` / `18` | `CN3_XLDH_CA2` (`early=1, exp=2`) tính `621p / 623p`, HR ghi `7,75h` (`18/12` còn `raw=5`, `BR-00.2 FAIL`) | Xác nhận chính sách `early=1` cho `CN3_XLDH_CA2` |
| `PMK00182` | `2026-12-19` | SQL tính `547p (9,12h)` (`Excess Punches`), Excel HR đang ghi `8,0 giờ` | Xác nhận có duyệt vào sớm `07:53` (`Cho Phép Vào Sớm = 1`) hay không |
| File Excel HR | Ô `Y13` (`2026-12-21`) | Đang lỗi công thức `#VALUE!` | Sửa lỗi ô `Y13` để chế độ tự động nhận diện tháng hoạt động lại bình thường |
