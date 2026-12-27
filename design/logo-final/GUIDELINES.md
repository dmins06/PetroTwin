# PetroTwin — Forecast P

Mẫu 2 được chọn: chữ P mở, biểu đồ giá tăng–giảm và điểm dự báo tách rời. Logo là biểu tượng nhận diện, không mô tả dữ liệu dự báo thật.

## Sử dụng
- Master: petrotwin-symbol.svg, petrotwin-horizontal.svg, petrotwin-stacked.svg, petrotwin-wordmark.svg.
- Màu chính: navy #0F172A (RGB 15, 23, 42). Đen #000000, trắng #FFFFFF cho bản đơn sắc. Không chỉ định Pantone; cần proof màu riêng nếu in.
- Giao diện dùng SVG đen trong nền sáng, đảo trắng trong nền tối. Favicon có nền navy để rõ trên cả hai chế độ.
- Chừa khoảng trống ngoài logo tối thiểu bằng bề rộng thân P (36/256 chiều cao canvas biểu tượng).
- Biểu tượng tiêu chuẩn từ 24 px. Dùng bản small cho favicon 16 px. Logo ngang nên cao ít nhất 28 px.
- Không kéo méo, thêm bóng, đổi vị trí điểm dự báo hoặc đổi tỷ lệ giữa chữ và biểu tượng.
- Font nền: DejaVu Sans Bold, đã chuyển outline thành SVG path. Xem FONT-LICENSE.txt. Chữ không cần cài font khi hiển thị.

## Tệp bàn giao
icons/ chứa bản đen/trắng/navy, app icon, PNG và bộ web icons. lockups/ chứa logo ngang đen/trắng và PNG. presentation.html minh họa README, terminal, website và app icon. Các bản concept được giữ trong ../logo-concepts/.

## Áp dụng
Đã cập nhật desktop/mobile trong TradingSidebar.tsx và header mobile PetroTwinWorkspace.tsx, README, metadata favicon và manifest. JPG cũ được giữ để lưu trữ nhưng không còn được tham chiếu.

## Kiểm tra
Đã xem ảnh render logo; biểu tượng qua SVG audit. Audit logo chữ có cảnh báo góc nét của font và độ phức tạp, không phải lỗi SVG. Chưa tra cứu pháp lý nhãn hiệu. Logo giữ nguyên hình học mẫu 2 đã chọn; bản small tăng kích thước điểm dự báo.

Kiểm tra tích hợp: TypeScript (`npm run typecheck`) và `git diff --check` đạt; đường dẫn icon trong manifest tồn tại. Chưa kiểm tra giao diện trong trình duyệt.
