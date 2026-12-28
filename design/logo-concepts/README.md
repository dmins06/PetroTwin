# PetroTwin — đề xuất thay logo

Trạng thái: ba hướng concept, chờ chọn trước khi thay trong ứng dụng.

## Brief
Nền tảng dự báo giá nhiên liệu Việt Nam và phân tích thị trường năng lượng. Giả định phong cách: chính xác, vững chắc, gọn, phù hợp terminal. Giữ tên PetroTwin và khả năng dùng đơn sắc. Logo JPG cũ có khoảng trống lớn, chữ nhỏ và quỹ đạo mảnh khi hiển thị ở chiều cao 32 px. Chưa có dữ liệu về mức độ nhận diện thương hiệu hoặc đối thủ trực tiếp.

## Khám phá
Tránh giọt dầu, quả địa cầu, biểu đồ mũi tên và quỹ đạo nguyên tử quá quen thuộc. Từ khóa: Petro → năng lượng; Twin → cặp, đối chiếu; dự báo → tín hiệu, khoảng thời gian; terminal → chính xác.

Các ý tưởng đã cân nhắc (đánh giá thiết kế trên thang 5: rõ ý / khác biệt / đơn giản / phù hợp / thu nhỏ):
- A: chữ T âm bản trong lòng P, 5/4/5/5/4.
- B: hai đường gấp cùng hướng, lệch một nhịp, 4/4/5/5/5.
- C: chữ P với vòng cung mở ở chân, 4/3/5/4/5.
- Hai giọt dầu đối xứng, 4/2/4/4/3.
- Trục thời gian xuyên chữ P, 3/3/3/5/3.
- Chữ T kép trong ô vuông, 3/2/5/4/4.
- Chữ PetroTwin với hai chữ T nối nhau, 3/4/3/4/2.
- Vòng quỹ đạo đôi quanh P, 4/2/2/4/2.

## Hình học và kiểm tra
A: thân P rộng 40 đơn vị, bầu tròn bán kính 64, chữ T khoét âm. V2 mở rộng lòng T để tăng độ rõ khi thu nhỏ.
B: hai dải gấp 45 độ, độ dày 40, đặt lệch nhau để biểu đạt cặp tín hiệu.
C: vòng cung bán kính ngoài 72, trong 32, thân 40; V2 hợp nhất đường bao để loại đường nối và dịch trái 4 đơn vị.

Đã xem ảnh render hai vòng và kiểm tra SVG bằng script; ảnh so sánh có mẫu 64/32/16 px. Các biểu tượng không chứa chữ live, raster, filter hoặc gradient. Lockup là bản thử với chữ DejaVu Sans còn ở dạng text, chưa phải master bàn giao. Thư viện chỉ được dùng để nghiên cứu cấu trúc, không sao chép. Chưa thực hiện tra cứu nhãn hiệu.

## Thay thế sau khi chọn
Các điểm dùng hiện tại: frontend/src/components/TradingSidebar.tsx (desktop và mobile), README.md; bổ sung favicon trong metadata/layout của frontend. Giữ bản cũ cho tới khi chốt hướng theo checkpoint của skill logo-design.
