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
2. **Học sinh** nhập từng bước rồi nhấn Enter. Mỗi bước nhận một trong các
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

## 9. Kiểm thử

```bash
cd apps/api
uv run pytest src/tests/services/math_steps src/tests/routers/test_assignments_router_wiring.py -q
STACK_LIVE_URL=http://127.0.0.1:3080/grade uv run pytest src/tests/services/math_steps/test_stack_live.py -q
cd ../web && bun test --isolate ./tests/math-steps-stack.test.mjs
```

Test live bị bỏ qua nếu không đặt `STACK_LIVE_URL`. Đã kiểm tra thêm trên
máy local: migration trên Postgres thật, khoá Redis, rate limit với Redis
thật, và giao diện tiếng Việt ở màn hình rộng 390px và desktop bằng trình
duyệt.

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
| Helper phía client | `apps/web/lib/assignments/mathSteps.ts` |
| Test | `apps/api/src/tests/services/math_steps/`, `apps/web/tests/math-steps-stack.test.mjs` |

## 11. Giới hạn đã biết và việc còn lại

- **Cần staging**: đo sức tải thật trên amd64 để chọn `STACK_MAX_CONCURRENCY`,
  `GOEMAXIMA_QUEUE_LEN` và số container; kiểm tra mạng API → STACK; chạy
  migration theo quy trình deploy thật; thử nhiều pod; thử trên điện thoại.
- Rate limit có thể lọt thêm khoảng 1 lượt mỗi tiến trình API khi nhiều
  request đến đúng cùng lúc (bộ giới hạn dùng chung có từ trước).
- STACK ngừng lâu với trên 50 bài bị hoãn thì các bài mới hơn phải chờ đến
  khi STACK hoạt động lại.
- Đổi cấu hình chấm điểm của bài tập sẽ chấm lại mọi bài qua STACK ngay trong
  request của giáo viên; với lớp đông, request này có thể chậm.
- Mới dịch tiếng Việt, tiếng Anh và tiếng Ả Rập; các ngôn ngữ khác hiện tiếng Anh.
- Phương trình hiển thị cho học sinh vẫn theo cú pháp Maxima (`x^2`, `*`);
  chỉ phần xem trước của giáo viên dùng KaTeX (phép chia hiển thị `a/b`).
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
- `stack_preview` không có rate limit riêng (chỉ giáo viên gọi, dùng chung
  giới hạn số lượt gọi STACK cùng lúc).
- Tool AI chỉ tạo được đề bậc nhất.
