# LAN Share

临时局域网共享页。消息和文件只在本次服务运行期间有效，服务关闭后自动清空。

## 运行

```powershell
pip install -r requirements.txt
python main.py
```

## 配置

编辑 `config.json`：

- `port`: 服务端口
- `max_upload_mb`: 单文件上传上限
- `max_message_length`: 单条消息最大长度
- `max_nickname_length`: 昵称最大长度
- `history_limit`: 本次运行保留的消息数量
- `temp_upload_dir`: 本次运行的临时上传目录

## 访问

服务启动后，在同一局域网设备中打开：

```text
http://你的电脑IP:8000
```
