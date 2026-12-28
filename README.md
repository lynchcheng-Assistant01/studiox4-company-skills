# StudioX4 Skills Pack

在可操作本機檔案的 Codex 中說「請從 GitHub 的 lynchcheng-Assistant01/studiox4-company-skills 安裝或更新 StudioX4 Skills Pack，並驗證版本」。

## AI 安裝與更新

1. 只用官方來源 https://github.com/lynchcheng-Assistant01/studiox4-company-skills 的 main。每次都在新的暫存目錄取得最新版，記下提交。沒有權限時請停止，勿改用同名庫。
2. 執行下列指令。使用目前帳號，不需要管理員。Mac 只執行 Mac 那行，Windows 64 位元只執行 Windows 那行。

```sh
git -c core.autocrlf=false clone --depth 1 --branch main https://github.com/lynchcheng-Assistant01/studiox4-company-skills.git
cd studiox4-company-skills
git rev-parse HEAD
# Mac
./StudioX4-Mac --non-interactive
# Windows PowerShell
.\Install-Windows.exe --non-interactive
```

3. 沒有 Git 時，可透過 GitHub API 讀 main 的提交，按同一提交取得 manifest.json、manifest.sig、對應平台執行檔和清單列出的 skills 檔案，保持相對路徑與原始位元組。不要關閉系統防護。Windows ARM 需要 x64 模擬。若平台限制或無法寫入本機，說明限制，不回報已安裝。
4. 退出碼須為 0。以使用者家目錄為基準，確認 .agents/studiox4-version.json 與 manifest.json 一致，逐檔核對 .agents 下的 SHA-256。回報版本、入口數、提交。請使用者重新開啟 Codex 並開新對話試用。

> $studiox4-team-drawing-set 請讀取施工圖技能，確認能找到空間圖系，先不要改檔。

只更新目前使用者 .agents/skills 中本包的 studiox4-team 技能。舊版備份在 .agents/studiox4-backup-*。沒有背景連線。下次對 AI 說同一句即可更新。SketchUp 及個別腳本另需相應軟體。
 
## 這一版可以怎麼用


| 工作 | 直接交辦 |
| --- | --- |
| [攝影渲染與提案](skills/studiox4-team-editable-model/references/visual-presentation.md) | `$studiox4-team-editable-model` 請用攝影渲染與提案。補一張看懂動線的大景和一張收邊近景，配平面讓沒到過現場的人也能讀懂。 |
| [設計敘事與旁白稿](skills/studiox4-team-model-guide/references/design-narrative.md) | `$studiox4-team-model-guide` 幫我寫一段給客戶看的設計說明，說清楚為什麼把桌子轉向。 |
| [影片剪輯與審片](skills/studiox4-team-model-guide/references/video-editing.md) | `$studiox4-team-model-guide` 比對回剪前後的畫面和字幕，片尾要原樣保留。先交審片意見。 |
| [設計與建模](skills/studiox4-team-editable-model/SKILL.md) | 接續我手改的櫃體與燈位，查開孔、機電端點、施工圖符和設備檢修。 |
| [測繪與拆留](skills/studiox4-team-survey-to-sketchup/SKILL.md) | 依補量資料複核牆線，分清拆除交底與續畫底圖。 |
| [施工圖](skills/studiox4-team-drawing-set/SKILL.md) | 從現場找得到的面標尺寸，校核立面門向和逐頁 CAD。 |
| [細部構造](skills/studiox4-team-detail-design/SKILL.md) | 查抽盤拉到底好不好取物，從頭到尾會不會碰到把手。 |
| [模型導覽](skills/studiox4-team-model-guide/SKILL.md) | 從照片點到新版詳圖，再回到剛才看的零件。 |
| [基地](skills/studiox4-team-site-model/SKILL.md) | 校回基地座標，保留等高線及街廓輪廓。 |
| [排版](skills/studiox4-team-layout-aesthetics/SKILL.md) | 讓合夥人翻一份簡報就能看懂使用動線。 |

Studio X4 保留工作方法與工具的權利。版面指南保留原 MIT 授權，見 [授權文件](skills/studiox4-team-layout-aesthetics/references/LICENSE.md)。
