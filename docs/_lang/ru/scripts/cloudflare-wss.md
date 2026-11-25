# Cloudflare Tunnel для HTON VLESS/WSS

HTON запускает отдельный Xray и коннектор именованного туннеля. Xray слушает
`127.0.0.1:18080` в общем сетевом пространстве контейнеров. Docker не публикует
порт. TLS завершается на Cloudflare.

Создайте в Cloudflare именованный управляемый туннель и маршрут для тестового
домена на `http://127.0.0.1:18080`. Разрешите WebSocket. Чтобы скрыть адрес
самого VPS, не публикуйте его в A или AAAA. Для публичного прямого резерва
используйте отдельный VPS.

Из установленного HTON создайте каталог `.secrets/cloudflare-wss/` с правами
0700. Файлы `hostname`, `image` и `token` должны иметь права 0600. Укажите
публичный домен, официальный образ `cloudflare/cloudflared@sha256:…` версии
2025.4.0 или новее и токен коннектора соответственно.

```sh
python3 lib/minimum/cloudflare_wss.py prepare
python3 lib/minimum/cloudflare_wss.py up
python3 lib/minimum/cloudflare_wss.py status
```

Импортируйте приватный `profile.uri` в D6ton. В Discovery привяжите
`test.server_id` к записи Taenarum и задайте URI в
`test.protocols.vless-wss`. Проверьте `--iface=direct` и контрольный
`--iface=wsl`, а с внешнего узла проверьте недоступность порта origin по IP.
Команда `down` останавливает контейнеры и сохраняет профиль.
