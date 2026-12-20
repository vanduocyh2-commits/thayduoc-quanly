'use strict';
(() => {
  const statusBox = document.getElementById('status');
  const message = document.getElementById('message');
  const connect = document.getElementById('connect');
  const refresh = document.getElementById('refresh');
  if (!statusBox || !message || !connect || !refresh) return;

  async function check() {
    statusBox.textContent = 'Đang kiểm tra trạng thái kết nối…';
    statusBox.className = 'status';
    message.textContent = '';
    connect.disabled = true;
    try {
      const response = await fetch('/api/drive/status', {
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { Accept: 'application/json' }
      });
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || data.message || 'Không thể kiểm tra trạng thái. Hãy đăng nhập bằng tài khoản quản trị.');
      }
      if (!data.configured) {
        statusBox.textContent = 'Chưa đủ cấu hình OAuth. Kiểm tra GOOGLE_DRIVE_CLIENT_ID và GOOGLE_DRIVE_CLIENT_SECRET trên Render.';
        statusBox.className = 'status error';
        return;
      }
      statusBox.textContent = data.connected
        ? 'Đã kết nối Google Drive. Tệp mới đủ điều kiện lưu trên Drive.'
        : 'Chưa kết nối Google Drive. Bấm nút bên dưới để cấp quyền.';
      statusBox.className = 'status' + (data.connected ? ' ok' : '');
      connect.disabled = false;
    } catch (error) {
      statusBox.textContent = error && error.message ? error.message : 'Không thể kiểm tra trạng thái Google Drive.';
      statusBox.className = 'status error';
      connect.disabled = true;
    }
  }

  connect.addEventListener('click', () => {
    connect.disabled = true;
    message.textContent = 'Đang chuyển đến Google để xác nhận quyền truy cập…';
    window.location.assign('/api/drive/oauth/start');
  });
  refresh.addEventListener('click', check);
  check();
})();
