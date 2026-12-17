# MyNet Ping Monitor

Ekadhik IP/destination e ek sathe ping kore network e packet loss ache kina dekhay.
Loss hole beep (awaj) dey. MyNet ERP theke alada ekta Windows desktop tool.

## Download (Python lagbe na)

[Releases → latest](../../releases/tag/latest) theke `MyNetPingMonitor.exe` download kore
double-click korun. `main` e protita push e GitHub Actions notun exe banay.

Antivirus jodi notun exe ke sondeho kore, exception e add korun.

## Ki ki kore

- Joto khushi IP/host add kora jay. Shob gulo ek sathe ping hoy.
- Host ar IP alada column e dekhay (host name dile IP ber kore, IP dile reverse DNS name).
- Protita IP er alada timeout: add korar somoy Timeout (ms) din, pore row e double-click kore ba select kore "Timeout set" chepe bodlano jay.
- **Latency graph** ("Graph" button ba row e right-click): ms er line graph, 1 min theke 1 ghonta. Niche protita host er sari te lal dag = loss. Mouse rakhle oi somoyer ms dekhay.
- **Sesh 20 ping** column e choto bar graph (sparkline), × = loss.
- **Jitter ms**: por por ping er ms koto upor-niche korche.
- **Traceroute** button (ba right-click): select kora host er `tracert` alada window e.
- Alada awaj: loss e ekta uchu "tuk", thik hole duita choto awaj ("Thik hole o awaj" off kora jay).
- Prottek host er Status (OK / SLOW / LOSS), last ms, Sent, Lost, Loss %, sesh 20 ta ping e loss %, ar sesh loss er somoy.
- Rong: shobuj = OK, holud = latency beshi, lal = loss.
- Loss hole beep. "Awaj dibe koyta loss por por" diye thik korun koyta packet por por harale awaj dibe.
- Mute button. Loss chola kale window title e "⚠ LOSS" dekhay.
- Host list `ping_monitor_hosts.json` e save thake. Loss/up er log `ping_monitor_log.txt` e thake (exe er pashei).

## Source theke chalano

Python 3 (python.org, "Add to PATH" tick) install kore:

    python ping_monitor.py

Nijer PC te exe banate: `build_exe.bat` e double-click korun. Exe `dist\` folder e ashbe.
