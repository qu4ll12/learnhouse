# MATH_STEPS + STACK pilot: đặc tả thay đổi

Nhánh `feat/math-steps-stack-pilot` (fork `qu4ll12/learnhouse`), nằm trên
`chore/remove-podcasts-and-communities`.

## 1. Tóm tắt

Thêm loại task **MATH_STEPS**: học sinh giải phương trình từng bước, mỗi bước
được kiểm tra ngay, server chấm lại khi nộp.

| Loại đề | Bộ kiểm tra | Nhận diện |
|---|---|---|
| Bậc nhất (mặc định) | MATHCDT v1, chạy trong API | `contents` không có `checker_version` |
| Nâng cao (pilot) | STACK + Maxima, dịch vụ ngoài | `contents.checker_version = "stack_v1"` |

Đề STACK là phương trình/bất phương trình tự do do giáo viên gõ, **không có
đáp án giáo viên**. STACK kiểm tra từng bước bằng `EquivFirst` với
`ta:[đề]`, rồi quyết định "đã giải xong" bằng một vị từ Maxima: dòng cuối là
một cây `or`/`and` mà mỗi lá có dạng `biến QUAN_HỆ hằng số thực` (hoặc
`hằng số QUAN_HỆ biến` với bất đẳng thức).

Loại đề đã kiểm tra trên STACK local (chuỗi đúng → hợp lệ và giải xong,
chuỗi sai → sai): bậc hai nghiệm vô tỉ (`x^2-4*x+1=0`), ẩn ở mẫu
(`x^2/(x-1)=1/(x-1)`), trị tuyệt đối (`abs(x-1)=3`), bất phương trình bậc
nhất (`-2*x>4`), bất phương trình bậc hai (`x^2-5*x+6<0`), hệ hai phương
trình bậc nhất (`x+y=3 and x-y=1`). Đề bậc hai cũ (hệ số a, b, c) vẫn chạy.

## 2. Luồng sử dụng

1. **Giáo viên** thêm task "Math steps" và chọn *Bậc nhất* hoặc *Nâng cao
   (STACK)*; cả hai đều nhập phương trình tự do. Với STACK, nút *Xem trước*
   gọi `stack_preview`: hiển thị phương trình bằng KaTeX, nghiệm Maxima tìm
   được, hoặc cảnh báo/lý do lỗi. Khi lưu, server kiểm tra lại; đề ngoài
   phạm vi bị từ chối với lý do cụ thể.
2. **Học sinh** nhập từng bước rồi nhấn Enter (đề STACK: ô MathLive, Enter
   hoặc nút *Kiểm tra bước*, có bàn phím toán trên thiết bị cảm ứng, mục 8).
   Đề và các bước đã nhập hiển thị bằng KaTeX. Mỗi bước nhận một trong các
   trạng thái: hợp lệ còn dang dở / giải xong / sai / cú pháp chưa hỗ trợ /
   lỗi dịch vụ (có nút *Thử lại*, giữ nguyên dòng đang nhập). Chỉ thêm được
   bước mới sau một bước hợp lệ; bước sai thì "Lấy lại bước cuối".
3. **Mở lại bài**: các bước đã lưu được hiển thị lại. Với đề STACK, cả chuỗi
   được kiểm tra bằng **một** request (không phải mỗi dòng một request). Nếu
   chuỗi không hợp lệ (ví dụ giáo viên đã đổi đề), giao diện chia đôi các đoạn
   đầu của chuỗi (thêm tối đa ⌈log₂ n⌉ request) để đánh dấu bước sai đầu tiên;
   các bước sau đó không được đánh dấu.
4. **Nộp bài**: server tự chấm lại toàn bộ chuỗi từ đề gốc đã lưu. Điểm
   client gửi lên (luôn là 0) bị bỏ qua. Chấm theo kiểu tất cả hoặc không:
   mọi bước hợp lệ và bước cuối là đáp số đầy đủ.

## 3. Dữ liệu

```jsonc
// AssignmentTask.contents, đề STACK
{ "checker_version": "stack_v1", "equation": "x+y=3 and x-y=1", "explanation": "…" }
// Đề STACK cũ (vẫn hợp lệ, stack_coefficients bị bỏ qua)
{ "checker_version": "stack_v1", "equation": "x^2-5*x+6=0",
  "stack_coefficients": [1, -5, 6], "explanation": "…" }
// AssignmentTask.contents, đề bậc nhất
{ "equation": "2(x+3)=10", "explanation": "…" }
// AssignmentTaskSubmission.task_submission
{ "steps": ["(x-2)*(x-3)=0", "x=2 or x=3"] }
```

- Không cần migration dữ liệu: đề cũ đã lưu `equation`, và `equation` cũ
  qua được allowlist. Sửa đề cũ bằng giao diện mới sẽ bỏ `stack_coefficients`.
- **Allowlist** (thay cho nguyên tắc cũ "giáo viên không gửi được nội dung
  tuỳ ý cho STACK"): `equation` là chữ duy nhất của giáo viên đi vào định
  nghĩa câu hỏi STACK, nên server kiểm tra nó bằng tokenizer
  (`validate_stack_equation`) ở mọi lần tạo/sửa, kiểm tra bước và chấm:
  - tối đa 200 ký tự, chỉ dấu cách là khoảng trắng;
  - chỉ có: số (tối đa 6 chữ số phần nguyên và 6 chữ số phần thập phân),
    biến `x`, `y`, `+ - * / ^ ( )`, `= < > <= >=`, hàm `sqrt(`/`abs(`,
    từ `and`/`or`. Mọi ký tự/tên khác bị từ chối (`: ; $ ? ' " \ % ! [ ] , #`,
    `system`, `ev`, `nounand`, `xy`, `e`, ký tự ngoài ASCII…). Không có dấu
    phẩy vì không có hàm nhiều đối số, và dấu phẩy ở cấp ngoài sẽ tách list `ta`;
  - phải viết `*` (`2x`, `x(`, `)(` bị từ chối); số mũ là số nguyên 0–10,
    không có mũ chồng, tối đa 6 dấu `^`; chia cho hằng 0 bị từ chối;
  - ngoặc cân bằng; quan hệ và `and`/`or` chỉ ở ngoài ngoặc; mỗi vế của
    `and`/`or` có đúng một quan hệ; có ít nhất một biến;
  - `sqrt` có biến bên trong (phương trình vô tỉ) bị từ chối;
  - đề đã ở dạng đáp số (`x=3`, `x=1 and y=2`) hoặc đồng nhất thức
    (`x+1=x+1`, `x^2>=0`) bị từ chối; phần này do STACK kiểm tra khi tạo/sửa.
- Trong `ta`, server đổi `and`/`or` thành `nounand`/`nounor`; dòng đầu gửi
  STACK vẫn là `equation` với `and`/`or` như học sinh gõ.
- Học sinh nhận được `checker_version` nhưng **không** nhận `stack_*`.
- Migration `m4t5h6s7t8e9` thêm giá trị enum `MATH_STEPS`. Downgrade không gỡ
  được giá trị enum (giới hạn của Postgres).

## 4. API

**`POST /assignments/{a}/tasks/{t}/check_step`** `{ previous, current }` →
`{ status, feedback, reason, example, terminal }`

- Đề bậc nhất: `previous` là dòng ngay trước.
- Đề STACK: `previous` = phương trình gốc + các bước trước, nối bằng `\n`;
  `current` = bước mới. Bắt buộc đăng nhập.
- `status`: `valid` | `invalid` | `unsupported` | `check_failed`;
  `terminal = true` khi đã giải xong.
- Chỉ để phản hồi, không ảnh hưởng điểm.

**`POST /assignments/{a}/tasks/stack_preview`** `{ equation }` →
`{ status, reason, message, params, solution }` (chỉ người có quyền sửa task
của bài tập). `reason` là mã lý do (ví dụ `implicit_multiplication`,
`no_real_solution`) để giao diện dịch cùng `params`; `message` là câu tiếng Anh
cho client API.

- `status`: `ok` | `no_real_solution` | `unsolved` | `invalid` | `check_failed`.
- Server chạy allowlist, rồi nhờ Maxima giải: `fourier_elim`, nếu không đổi
  gì thì `solve`. `emptyset` hoặc mọi nghiệm chứa `%i` → `no_real_solution`;
  `universalset` → `invalid` (đồng nhất thức); kết quả không ở dạng nghiệm →
  `unsolved`. Đề có `or` không được giải, chỉ kiểm tra dạng đáp số → `unsolved`.
- `solution` là chuỗi Maxima, ví dụ `[x = 2-sqrt(3),x = sqrt(3)+2]`,
  `[2 < x,x < 3]`, `[x = 4] or [x = -2]`, `[x = 2,y = 1]`, `emptyset`.
- STACK chưa cấu hình, lỗi hoặc bận → `check_failed` (HTTP 200).
- Gọi quá 30 lần giải mỗi phút → 429 kèm `Retry-After` (mục 6).

**Tạo/sửa task**: server kiểm tra cấu hình:

- Allowlist sai, `invalid`, `no_real_solution`, hoặc server chưa cấu hình
  STACK → 400, `detail = { code, message, params }`; `code` dùng chung mã với
  `reason` ở trên, `message` bắt đầu bằng `Invalid MATH_STEPS checker configuration:`.
- `unsolved` → vẫn lưu (giao diện chỉ cảnh báo khi xem trước).
- STACK lỗi hoặc bận khi cần giải → 503, không lưu; giáo viên thử lại.
- Chỉ gọi STACK khi phương trình STACK mới hoặc thay đổi, nên sửa lời giải
  mẫu vẫn được khi STACK lỗi. Đề bậc nhất cũ cũng chỉ bị kiểm tra lại khi
  phương trình thay đổi.
- Khi task đã có bài làm của học sinh (kể cả đang làm dở), không đổi được
  `equation` hay `checker_version` → 400 `equation_locked`. Lý do: các bước đã
  lưu được kiểm tra theo đề cũ, và chấm lại sẽ tốn một lượt gọi STACK cho mỗi
  học sinh. Muốn đổi đề thì tạo task mới.

## 5. Khi STACK lỗi hoặc quá tải

| Tình huống | Kết quả |
|---|---|
| Kiểm tra bước khi STACK lỗi | `check_failed`, học sinh bấm *Thử lại* |
| Nộp bài (tự chấm) khi STACK lỗi | Bài giữ trạng thái SUBMITTED, không bị chấm 0 |
| Giáo viên chốt điểm tay khi STACK lỗi | 503, không chốt; giáo viên thử lại hoặc chấm tay task đó |
| Bài SUBMITTED bị hoãn | Job chấm lại tự xử lý (mục 6) |

## 6. Bảo vệ tải

- **Rate limit**: tối đa 30 lần kiểm tra STACK mỗi phút cho mỗi học sinh;
  vượt thì trả 429 kèm `Retry-After`. Đề bậc nhất không bị giới hạn.
  `stack_preview` có giới hạn riêng: 30 lần giải mỗi phút cho mỗi giáo viên
  (key `stack_preview:{user}`, không dùng chung với học sinh). Lượt bị
  allowlist từ chối không gọi STACK nên không bị tính. Giao diện hiện 429 như
  `check_failed` (giáo viên bấm *Xem trước* lại sau).
- **Giới hạn số lượt gọi STACK cùng lúc**: tối đa `STACK_MAX_CONCURRENCY`
  (mặc định 10) lượt mỗi worker API. Khi đầy, kiểm tra bước báo lỗi dịch vụ
  ngay thay vì xếp hàng; chấm bài thì chờ tối đa 8 giây để có chỗ. Mục đích:
  quá tải thì chỉ người đến sau bị lỗi, thay vì cả lớp cùng quá thời gian.
  Đo trên máy local với 40 lượt kiểm tra cùng lúc: trước khi có giới hạn,
  mọi lượt mất 8–14 giây và phần lớn lỗi; sau khi có giới hạn, 10 lượt hợp
  lệ trong khoảng 3 giây, 30 lượt báo lỗi ngay sau khoảng 0,5 giây.
- **Job chấm lại**: 10 phút một lần (bắt đầu sau 2 phút từ khi khởi động),
  chấm lại tối đa 50 bài SUBMITTED bị hoãn vì STACK hoặc Judge0 lỗi, rồi gửi
  webhook, thông báo cho học sinh và kiểm tra cấp chứng chỉ như lúc nộp.
  Có khoá Redis để nhiều worker không chạy trùng.

## 7. Cấu hình

| Biến môi trường | Ý nghĩa |
|---|---|
| `STACK_API_URL` | URL đầy đủ của endpoint STACK `/grade`. Không đặt thì không tạo được đề STACK. |
| `STACK_MAX_CONCURRENCY` | Số lượt gọi STACK cùng lúc mỗi worker, mặc định 10 |
| `LEARNHOUSE_ASSIGNMENT_REGRADE_DISABLED` | Đặt bất kỳ giá trị nào để tắt job chấm lại |

Redis cần được cấu hình để khoá của job chấm lại và rate limit có hiệu lực
giữa các worker.

## 8. Cú pháp cho học sinh (đề STACK)

Theo Maxima: `*` cho phép nhân, `^` cho luỹ thừa, `sqrt(…)`, `abs(…)`,
`< > <= >=`, `or`/`and` giữa các điều kiện. Ví dụ: `(x-2)*(x-3)=0` rồi
`x=2 or x=3`; `x>2 and x<3`; `x=2 and y=1`. Học sinh gõ `or`/`and`,
không gõ `nounor`/`nounand`.

**Ô nhập MathLive** (chỉ đề STACK, chỉ màn hình học sinh; đề bậc nhất và ô
phương trình của giáo viên vẫn là ô chữ). Học sinh gõ như công thức: `/` tạo
phân số (→ để ra khỏi mẫu số), `|` tạo trị tuyệt đối, `^` tạo số mũ, `abs`
cũng tạo trị tuyệt đối. Client lấy `getValue('ascii-math')`, đổi `|…|` thành
`abs(…)` và gộp khoảng trắng (`mathliveToMaxima`); bước gửi đi và lưu vẫn là
chuỗi Maxima như trước. MathLive 0.111.4 cho ra (đã thử trên STACK local, khoá
bằng `TestMathLiveStringsLive`):

| Học sinh gõ | Chuỗi gửi STACK |
|---|---|
| `x^2` | `x^2` |
| `(x-1)/(x+2)` | `((x-1))/((x+2))` |
| `-1/2` | `-(1)/(2)` |
| `sqrt3` | `sqrt(3)` |
| `<=` | `<=` |
| `or`, `and` | không đổi |
| `2*x` | `2 * x` |
| `\|x-1\|` | `abs(x-1)` |
| `x^10` | `x^(10)` (đã tắt `smartSuperscript`, nếu không thành `x^1 0`) |

STACK nhận tất cả các chuỗi trên, kể cả nhân ngầm `2x` (`insertstars`).
"Lấy lại bước cuối" nạp chuỗi Maxima trở lại ô (`setValue(…, ascii-math)`),
gửi lại không sửa thì ra cùng chuỗi. Bước chỉ được gửi khi nhấn Enter hoặc
nút *Kiểm tra bước*, không gửi khi rời ô; ô chỉ đọc trong lúc chờ kiểm tra.
MathLive được tải động trong `useEffect`; nếu tải lỗi, ô chữ cũ hiện ra và
vẫn dùng được. Bàn phím toán (4 hàng: số, `+ − × ÷`, mũ, căn, trị tuyệt
đối, ngoặc, quan hệ, *hoặc*/*và*, mũi tên) chỉ tự hiện trên thiết bị cảm
ứng; không có phím Enter, gửi bằng nút *Kiểm tra bước*.

## 9. Kiểm thử

```bash
cd apps/api
uv run pytest src/tests/services/math_steps src/tests/routers/test_assignments_router_wiring.py -q
STACK_LIVE_URL=http://127.0.0.1:3080/grade uv run pytest src/tests/services/math_steps/test_stack_live.py -q
cd ../web && bun test --isolate ./tests/math-steps-stack.test.mjs
```

Test live bị bỏ qua nếu không đặt `STACK_LIVE_URL`. Đã kiểm tra thêm trên
máy local: migration trên Postgres thật, khoá Redis, rate limit với Redis
thật (pilot bậc hai), và giao diện tiếng Việt ở màn hình rộng 390px và
desktop bằng Chrome (sau khi chuyển sang phương trình tự do):

- giáo viên: xem trước `x^2-4*x+1=0` (ok, KaTeX), `x^2+1=0` (không có nghiệm
  thực), `x=3` và `2x+1=5` (bị từ chối, lý do tiếng Việt); lưu `abs(x-1)=3`;
  đổi phương trình khi đã có bài làm → bị khoá;
- học sinh: bước sai → "Lấy lại bước cuối" → giải xong; tải lại trang thấy
  đủ các bước; mở lại chuỗi sai chỉ đánh dấu bước sai đầu tiên; nộp bài →
  `GRADED`, 200/200.

Ô nhập MathLive (2026-11-27, Chrome, tiếng Việt, đề "Thử tay MathLive"):
gõ phân số, trị tuyệt đối, `or` → các bước hợp lệ và giải xong; rời ô không
gửi request; "Lấy lại bước cuối" với `x=-(7)/(2)` và `abs(x-1)=3` → ô hiện
phân số / `|x-1|`, gửi lại hợp lệ; gõ khi đang chờ kiểm tra không đổi ô;
chặn chunk mathlive → ô chữ hiện ra và thêm được bước; bước dài 118 ký tự ở
390px → trang không cuộn ngang (KaTeX tự xuống dòng); điện thoại giả lập
(cảm ứng) → bàn phím toán hiện, gõ `x−1=3 hoặc x−1=−3` → hợp lệ; desktop
không hiện bàn phím.

Script điều khiển Chrome nằm ngoài repo (`/tmp/ui-drive`), chưa thành skill
của dự án.

## 10. File chính

| Phần | File |
|---|---|
| Bộ kiểm tra STACK | `apps/api/src/services/courses/activities/math_steps/stack_v1.py` |
| Bộ kiểm tra bậc nhất | `apps/api/src/services/courses/activities/math_steps/v1_checker.py`, `terminal.py` |
| Kiểm tra cấu hình, check_step, chấm điểm | `apps/api/src/services/courses/activities/assignments.py` |
| Endpoint | `apps/api/src/routers/courses/assignments.py` |
| Job chấm lại | `apps/api/src/services/courses/assignment_regrade_scheduler.py` |
| Migration | `apps/api/migrations/versions/m4t5h6s7t8e9_add_math_steps_assignment_type.py` |
| Giao diện | `apps/web/app/orgs/[orgslug]/dash/assignments/[assignmentuuid]/_components/TaskEditor/Subs/TaskTypes/TaskMathStepsObject.tsx` |
| Ô nhập MathLive | `apps/web/app/orgs/[orgslug]/dash/assignments/[assignmentuuid]/_components/TaskEditor/Subs/TaskTypes/MathStepInput.tsx` |
| Helper phía client | `apps/web/lib/assignments/mathSteps.ts` |
| Test | `apps/api/src/tests/services/math_steps/`, `apps/web/tests/math-steps-stack.test.mjs` |

## 11. Giới hạn đã biết và việc còn lại

- **Cần staging**: đo sức tải thật trên amd64 để chọn `STACK_MAX_CONCURRENCY`,
  `GOEMAXIMA_QUEUE_LEN` và số container; kiểm tra mạng API → STACK; chạy
  migration theo quy trình deploy thật; thử nhiều pod; thử trên điện thoại.
- Rate limit có thể lọt thêm khoảng 1 lượt mỗi tiến trình API khi nhiều
  request đến đúng cùng lúc (bộ giới hạn dùng chung có từ trước).
- STACK ngừng lâu với trên 50 bài bị hoãn thì các bài mới hơn phải chờ đến
  khi STACK hoạt động lại. Mỗi bài chỉ được thử lại tối đa 6 lần trong 24 giờ
  (bộ đếm Redis); sau đó bài bị bỏ qua và nằm ở SUBMITTED cho giáo viên chấm
  tay, không tự nhận 0. Không có Redis thì không có giới hạn này. Khi STACK
  ngừng quá 1 giờ, các bài hoãn phải đợi bộ đếm hết hạn (24 giờ) mới được
  chấm lại.
- Dòng của học sinh chỉ được dùng tên `x, y, sqrt, abs, and, or` (không có
  `%`); `^` chỉ nhận số mũ nguyên 0–10 (`^N` hoặc `^(N)`), lũy thừa lồng
  nhau tối đa 2 tầng với tích số mũ ≤ 10; không có `!`, `**`, `^^`; số tối đa
  20 chữ số. Vi phạm → `unsupported` (không gọi STACK, chấm 0). Vì vậy
  `x^(-1)`, `x^(1/2)`, `pi`, `2e5` cũng bị từ chối. Dòng trùng đề được miễn.
- Các giới hạn trên không chặn được mọi đầu vào nặng: tích của nhiều thừa số
  (ví dụ khoảng 120 thừa số `(x+1)*(x+2)*…`, hoặc khoảng 80 thừa số `(x+i)^2`)
  vẫn làm STACK quá 8 giây. `check_step` khi đó trả `check_failed` (có rate
  limit và semaphore); bài nộp bị hoãn và chỉ thử lại tối đa 6 lần như trên.
- Bản nháp chấm AI tạo trước 2026-11-29 vẫn ghi MATH_STEPS là `scored_by: ai`;
  chấp nhận bản nháp đó vẫn đánh dấu `manually_graded`.
- Đổi cấu hình chấm điểm của bài tập sẽ chấm lại mọi bài qua STACK ngay trong
  request của giáo viên; với lớp đông, request này có thể chậm.
- Mới dịch tiếng Việt, tiếng Anh và tiếng Ả Rập; các ngôn ngữ khác hiện tiếng Anh.
- Đề và các bước hiển thị bằng KaTeX nhưng phép chia vẫn là `a/b` (không
  xếp phân số), nên `x=-(7)/(2)` hiện thành −(7)/(2); chuỗi KaTeX không đổi
  được thì hiện chữ thô.
- MathLive cố định ở 0.111.4 (chưa 1.0, API còn đổi giữa các bản nhỏ). Chunk
  tải chậm khoảng 830 KB (224 KB gzip) cộng 296 KB font. Menu của MathLive
  chưa dịch. Ô phương trình của giáo viên và đề bậc nhất vẫn là ô chữ.
- Nếu MathLive không tải được, ô chữ dùng cú pháp Maxima nhưng lời hướng dẫn
  vẫn nói về `/` và `|` (gõ `|x|` vào ô chữ sẽ bị từ chối).
- Bàn phím toán mới thử trên điện thoại giả lập trong Chrome, chưa thử trên
  máy thật (iOS/Android).
- Chưa hỗ trợ phương trình vô tỉ (`sqrt(x+2)=x`): Maxima không giải được
  và EquivFirst không kiểm tra được, nên allowlist chặn.
- Số thập phân được allowlist cho qua nhưng chưa kiểm thử với STACK.
- `fourier_elim`/`solve` có thể chậm; quá 8 giây (timeout STACK) thì xem
  trước báo `check_failed` và lưu trả 503. Giới hạn `^` là đếm số lượng,
  không phân tích độ lớn biểu thức.
- Một số đề Maxima giải không ra dạng nghiệm (ví dụ `x^3=1`,
  `x^5-x-1=0`) → `unsolved`: vẫn lưu được, giáo viên tự chịu trách nhiệm
  rằng học sinh đi được tới đáp số.
- Đề gây lỗi Maxima (ví dụ chia cho biểu thức bằng 0) trả về như STACK lỗi
  (`check_failed`/503), không có lý do rõ.
- Với hệ phi tuyến, một nghiệm có phần ảo ở một biến vẫn có thể hiện `ok`.
- Giáo viên chỉ biết phương trình bị khoá (`equation_locked`) khi bấm *Lưu*;
  ô nhập chưa bị vô hiệu hoá sẵn. Bài đã chấm trước khi có khoá giữ nguyên điểm.
- Rate limit của `stack_preview` chưa thử với Redis thật và chưa có thông báo
  riêng trên giao diện (hiện như lỗi dịch vụ).
- Chưa kiểm tra giao diện tiếng Ả Rập.
- Tool AI chỉ tạo được đề bậc nhất.

## 12. Nhật ký thay đổi

**2026-11-26: mở rộng từ bậc hai sang phương trình tự do**

1. *Thử trên STACK local (không sửa code).* Template cũ chấm đúng 6/7 dạng
   (bậc hai nghiệm vô tỉ, ẩn ở mẫu, trị tuyệt đối, bất phương trình bậc nhất
   và bậc hai, hệ hai phương trình); phương trình căn thì không, vì
   `EquivFirst` đòi mọi bước tương đương. Phát hiện: học sinh không gõ được
   `nounor`/`nounand`; `EqualComAss` khắt khe về cách viết đáp số;
   `x=%i or x=-%i` lọt qua.
2. *Thử bỏ đáp án giáo viên.* `ta:[đề]` đủ cho `EquivFirst`; vị từ "đã giải
   xong" đúng 15/15 trường hợp và chặn được nghiệm phức. Khi tạo đề,
   `fourier_elim` rồi `solve` giải được 7/8 đề.
3. *Bước 1 (commit `8e1e828a1`).* Giáo viên gõ phương trình tự do (allowlist ở
   server, mục 3); bỏ a, b, c và đáp án giáo viên; thêm `stack_preview`; đề
   cũ vẫn chạy, không cần migration.
4. *Kiểm tra trên Chrome và sửa lỗi (cùng commit).* Lý do từ chối trả về dạng
   mã và được dịch vi/en/ar thay vì câu tiếng Anh; mở lại chuỗi sai không còn
   đánh dấu ✓ cho mọi bước trước dòng cuối mà tìm bước sai đầu tiên (mục 2);
   nhãn ô phương trình gắn với ô nhập.
5. *Khoá phương trình (cùng commit).* Đổi phương trình khi đã có bài làm →
   400 `equation_locked` (mục 4), thay vì chấm lại mọi bài qua STACK.
6. *Rate limit cho `stack_preview`* (mục 6).

**2026-11-27: ô nhập MathLive cho học sinh (đề STACK)**

1. *Khoá chuỗi MathLive → STACK* (test live `TestMathLiveStringsLive`): các
   chuỗi ascii-math MathLive 0.111.4 cho ra đều được STACK nhận (mục 8).
2. *`mathliveToMaxima`*: đổi `|…|` thành `abs(…)`, gộp khoảng trắng; thanh
   không khớp được để nguyên cho server từ chối.
3. *`MathStepInput`*: ô MathLive tải động, chỉ cho đề STACK ở màn hình học
   sinh; Enter hoặc nút *Kiểm tra bước* mới gửi; tải lỗi thì dùng ô chữ cũ.
   Không đổi API và dữ liệu lưu.
4. *Hiển thị KaTeX* cho đề và các bước (cả đề bậc nhất).
5. *Bàn phím toán* trên thiết bị cảm ứng, nhãn *hoặc*/*và* dịch vi/en/ar.
6. *Lời hướng dẫn* mới cho học sinh (vi/en/ar).

**2026-11-29: sửa các lỗi từ review**

1. *`x=inf` được điểm tối đa (commit `989790913`).* Maxima coi `inf`/`minf`
   là hằng số nên `grade_stack_steps('2*x+3=7',['x=inf'])` trả
   `(valid, terminal=True)`. Nay dòng của học sinh chỉ được dùng tên
   `x, y, sqrt, abs, and, or` và không có `%` → `unsupported`; vị từ `rc(e)`
   thêm `freeof(inf/minf/infinity/und/ind)`, nên chỉ riêng lớp này cũng cho
   `x=inf` là chưa xong.
2. *Đầu vào nặng bị coi là STACK lỗi (commit `884b0f535`, `bc3cfa4ad`,
   `bd7f1e62b`).* `x=2^(2^30)` (STACK 500), `x=9^9^9`, `x=9999!`,
   `x=9**99999999`, `((x+x+x+x+x+x+x+x+1)^10)^10=1` (quá 8 giây) làm bài
   nộp kẹt ở SUBMITTED. Nay các dòng này bị chặn trước khi gọi STACK
   (`unsupported`, mục 11). Job chấm lại có giới hạn 6 lần mỗi bài trong
   24 giờ (Redis); quá giới hạn thì bài bị bỏ qua, không chiếm lượt của bài
   khác và để giáo viên chấm tay.
3. *Chấm AI ghi đè MATH_STEPS (commit `3a7d187be`).* MATH_STEPS nay nằm trong
   `CHECKER_SCORED_TYPES`: điểm lấy từ STACK, không đặt `manually_graded`.
   Khi STACK không chấm được, lượt chấm AI trả 503 trước khi trừ credit và
   gọi model, ghi một dòng FAILED; không ghi điểm 0. `_apply` bỏ qua dòng
   không có điểm.
