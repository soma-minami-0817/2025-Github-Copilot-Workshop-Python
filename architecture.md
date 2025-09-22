# ポモドーロタイマー Webアプリケーション アーキテクチャ案

## 1. ゴールと前提
- モック画像のUI（円形プログレス・残り時間・開始/リセットボタン・当日進捗）を再現
- Flask + HTML/CSS/JavaScript で実装
- MVPは単一ユーザ・WebSocketなしで動作、将来拡張しやすい構成
- 正確性（タイムドリフト最小化）、滑らかなUI、後付けのユーザ管理やリアルタイム機能を阻害しないレイヤ化

### 1.1 非機能要件 (NFR)
| 区分 | 要件 | 指標/メモ |
|------|------|-----------|
| パフォーマンス | タイマー表示遅延 | 1秒毎更新 / 500ms以内描画完了 |
| 時刻精度 | 25分セッション終了誤差 | ±2秒以内（スリープ復帰時は次同期で補正） |
| 可用性 | シングルインスタンス運用開始 | Docker化を想定 / 将来Gunicorn+WS |
| 拡張性 | WebSocket導入 | 既存service層インターフェース変更最小 |
| 保守性 | サイクロマティック複雑度 | service関数ごと10以下目標 |
| セキュリティ | CSRF対策 | POSTエンドポイントでトークン or SameSite Cookie |
| 観測性 | ログ | JSON構造: level, ts, event, session_id |
| テスト | コアロジックカバレッジ | timer_service/stat_service 80%+ |

### 1.2 スコープ外 (MVP時点)
- マルチユーザ認証
- モバイル最適化レイアウト（最低限レスポンシブ調整のみ）
- PWAオフラインキャッシュ / デスクトップ通知（Phase2以降）

## 2. タイマー管理方式
- サーバは開始/一時停止/再開/終了イベントと基準時刻を保持
- クライアントは高頻度描画（1秒ごと）・定期的にサーバと同期
- ページ再読込やタブ追加時はサーバから状態復元
- 将来: WebSocket / BroadcastChannel で即時同期

## 3. ドメインモデル
### 3.1 Session
| フィールド | 型 | 例 | 説明 |
|-----------|----|----|------|
| id | int (PK) | 101 | セッション識別子 |
| type | enum(FOCUS, SHORT_BREAK, LONG_BREAK) | FOCUS | 種別 |
| planned_duration_sec | int | 1500 | 予定秒数 |
| start_time | datetime(UTC) | 2025-09-22T00:00:00Z | 開始時刻 |
| end_time | datetime(UTC, nullable) | ... | 完了 / キャンセル確定時刻 |
| status | enum(RUNNING, PAUSED, COMPLETED, CANCELED) | RUNNING | 現在状態 |
| accumulated_pause_sec | int | 120 | 累計一時停止秒数 |
| last_paused_at | datetime(UTC, nullable) | ... | 直近PAUSE開始時刻 |
| created_at | datetime | | 監査用（拡張） |
| updated_at | datetime | | 監査用（拡張） |

### 3.2 将来モデル
- Event(session_id, event_type, timestamp)
- DailyStat(date, focus_session_count, focus_total_sec)

### 3.3 重要計算式
残り秒数 = `planned_duration_sec - ( now - start_time - accumulated_pause_sec )`

0以下になった時点で COMPLETE 処理（冪等）。

## 4. 状態遷移
```
     +-------------------+
     |       NEW         |
     +---------+---------+
         | start
         v
     +-------------------+
     |     RUNNING       |<-----------------+
     +----+---------+----+                  |
       | pause   | complete/reset        |
       v         v                       |
     +---------+  +-------------------+     |
     | PAUSED  |  |   COMPLETED       |     |
     +----+----+  +-------------------+     |
       | resume                           |
       +----------------------------------+

   reset(途中) => CANCELED (COMPLETEDとは別扱い)
```

ガード条件:
- start: 既にRUNNING/PAUSEDセッションが存在しないこと
- pause: 現状態 RUNNING
- resume: 現状態 PAUSED
- complete: RUNNING かつ 残り秒数<=0 (手動完了は許容)

エラーは HTTP 409 (競合) / 400 (不正遷移) を使い分け。

## 5. API設計（REST 詳細）

### 5.1 共通
レスポンスは `application/json; charset=utf-8`。時刻は ISO8601 UTC (`Z`)。
エラー形式:
```json
{ "error": { "code": "INVALID_STATE", "message": "Cannot pause when not running" } }
```

### 5.2 エンドポイント一覧
| メソッド | パス | 説明 | 主なリクエスト | 主なレスポンス (200) | エラー例 |
|----------|------|------|----------------|-----------------------|----------|
| POST | /api/timer/start | 新規開始 | `{ "type": "FOCUS", "durationSec"?: 1500 }` | session + remaining | 409 RUNNING存在 |
| POST | /api/timer/pause | 一時停止 | `{ "sessionId": 101 }` | session (status=PAUSED) | 400 状態不正 |
| POST | /api/timer/resume | 再開 | `{ "sessionId": 101 }` | session (status=RUNNING) | 400 状態不正 |
| POST | /api/timer/reset | 取消/中断 | `{ "sessionId": 101 }` | session (status=CANCELED) | 400 状態不正 |
| POST | /api/timer/complete | 強制完了(任意) | `{ "sessionId": 101 }` | session (status=COMPLETED) | 400 状態不正 |
| GET  | /api/timer/current | 現在進行中 or 最後のPAUSED | (なし) | session / null, remainingSec, serverTime | 200のみ |
| GET  | /api/stats/today | 当日集計 | (なし) | `{ "focusCount":4, "focusTotalSec": 6000 }` | - |

### 5.3 レスポンス例: /api/timer/current
```json
{
  "session": {
    "id": 101,
    "type": "FOCUS",
    "status": "RUNNING",
    "plannedDurationSec": 1500,
    "startTime": "2025-09-22T08:00:00Z",
    "accumulatedPauseSec": 120
  },
  "serverTime": "2025-09-22T08:10:05Z",
  "remainingSec": 385
}
```

## 6. フロントエンド構成
- `templates/`: base.html, index.html
- `static/css/`: main.css, timer.css
- `static/js/`: api.js, timer_state.js, ui_renderer.js, main.js

### 6.1 JS責務分離
| ファイル | 役割 |
|----------|------|
| api.js | fetchラッパ（エラー標準化、CSRFヘッダ付与） |
| timer_state.js | セッション状態 / 残り時間計算 (server offset 保持) |
| ui_renderer.js | DOM操作（時間表示・プログレス描画） |
| main.js | イベントバインド、定期同期、完了検知 |

### 6.2 プログレス描画
- SVG `<circle>` の stroke-dasharray で割合更新
- `progress = 1 - remainingSec / plannedDurationSec`
- アニメーションはCSSトランジション (0.3s) で滑らかに

### 6.3 タブ間同期 (v1)
- 30秒ごと `GET /api/timer/current`
- `visibilitychange` で即同期
- (v2) BroadcastChannel / WebSocket

## 7. バックエンド構成
```
/app
  __init__.py
  config.py
  extensions.py
  models.py
  repositories/
    session_repository.py
  services/
    timer_service.py
    stats_service.py
  routes/
    timer_routes.py
    stats_routes.py
  websocket.py（拡張）
  utils/
    time.py
```

## 8. 時刻と誤差対策
- サーバ送信startTimeを基準にクライアントで残り時間計算
- 30秒ごとやvisibilitychangeでサーバと再同期
- serverTimeを返し、`clientNow - serverTime` のオフセット補正
- オフライン中はローカルカウント継続 / 復帰後同期差分調整

## 9. 進捗集計
- サーバ側で当日（アプリ設定TZ）基準で集計
- focus_total_sec, focusCount を返却
- 計算式: FOCUSかつ status=COMPLETED の (planned_duration_sec もしくは実績) の合計
- 最適化候補: 当日初回アクセスのみDBクエリ→結果キャッシュ(短期 TTL 60s)

## 10. 設定・ビジネスルール
| キー | 例 | 用途 |
|------|----|------|
| FOCUS_DURATION | 1500 | 25分 |
| SHORT_BREAK_DURATION | 300 | 5分 |
| LONG_BREAK_DURATION | 900 | 15分 |
| LONG_BREAK_INTERVAL | 4 | 4回完了ごとにLongBreak提案 |
| APP_TIMEZONE | Asia/Tokyo | 日付切替基準 |
| MAX_RUNNING_SESSIONS | 1 | 同時実行制御 |

Long Break判定は `直近連続FOCUS完了数 % LONG_BREAK_INTERVAL == 0` 時。

## 11. テスト戦略
### 11.1 単体テスト
- timer_service: start/pause/resume/reset/complete, remaining計算境界 (残り1秒→0→負)
- stats_service: 日付跨ぎ, 途中キャンセル除外, Long Break含む集計

### 11.2 統合テスト (Flask test client)
- APIシナリオ: start→pause→resume→complete
- 異常: 二重start(409), 不正pause(400)

### 11.3 テストユーティリティ
- 時刻固定: time provider (utils.time.now()) を monkeypatch

### 11.4 カバレッジ目標
- services 80% / routes 70%

## 12. セキュリティ・拡張性
| 項目 | MVP | 将来 |
|------|-----|------|
| CSRF | SameSite=Lax Cookie + カスタムHeader | Flask-WTF token |
| 認証 | なし | JWT or Flask-Login |
| レート制限 | なし | Flask-Limiter (IP単位) |
| CORS | 同一オリジン前提 | SPA/モバイル向け設定 |
| ログ | 標準出力JSON | 集約 (ELK / Loki) |
| 監視 | 手動 | Prometheus metrics exporter |
| キャッシュ | なし | Redis (stats, WebSocket scaling) |

## 13. 開発フェーズ (ロードマップ)
| フェーズ | 内容 | 成果物 |
|----------|------|--------|
| 1 | MVP: Sessionモデル + 基本API + 単一ページUI | 動作する25分タイマー |
| 2 | 通知/音/LongBreak支援 | UX向上 |
| 3 | WebSocket同期 + Broadcast + キャッシュ | 複数タブ即時更新 |
| 4 | ユーザ管理 + 履歴/統計画面 | パーソナライズ |
| 5 | PWA/オフライン + モバイル最適化 | インストール可能アプリ |

## 14. 代表的シーケンスフロー
### 14.1 Start → Run → Complete
```
User -> Frontend: Click Start
Frontend -> API: POST /api/timer/start
API -> Service: start()
Service -> Repo: insert Session
Repo -> Service: Session(RUNNING)
Service -> API: Session JSON
API -> Frontend: {session, remainingSec, serverTime}
loop every second
  Frontend: tick() => calc remaining
end
Frontend (remaining<=0) -> API: POST /api/timer/complete
API -> Service: validate & complete
```

### 14.2 Pause / Resume
```
User -> Frontend: Click Pause
Frontend -> API: POST /api/timer/pause
Service: update accumulated_pause_sec 一時停止開始記録
Resumeも同様
```

## 15. エラーハンドリングポリシー
| ケース | HTTP | code | メッセージ例 |
|--------|------|------|--------------|
| 二重start | 409 | SESSION_ALREADY_RUNNING | A session is already running |
| 状態不正 | 400 | INVALID_STATE | Cannot pause a non-running session |
| ID未存在 | 404 | NOT_FOUND | Session not found |
| 汎用 | 500 | INTERNAL_ERROR | Internal server error |

## 16. ロギング例
```json
{"level":"INFO","ts":"2025-09-22T08:00:00Z","event":"session_start","session_id":101,"type":"FOCUS","duration":1500}
```

## 17. 未来の拡張アイデア
- 週間/カレンダー可視化
- Export (CSV / JSON)
- AI コーチング (集中時間分析)
- Gamification (バッジ, 連続記録 streak)

## 18. リスクと軽減策
| リスク | 内容 | 軽減策 |
|--------|------|--------|
| タイマーずれ | タブ休止時 setInterval 遅延 | サーバ基準差分再計算 + visibility同期 |
| 二重セッション | 多重クリック | start 内トランザクション & UNIQUE 制約 |
| データ破損 | 強制終了 | 重要操作は atomic commit |
| 将来WebSocket導入時差分 | API契約変更 | service層公開関数を安定化 |

## 19. 実装ガイド (抜粋)
### 19.1 Service関数インターフェース
```python
class TimerService:
    def start(self, type: str, duration_sec: int | None = None) -> Session: ...
    def pause(self, session_id: int) -> Session: ...
    def resume(self, session_id: int) -> Session: ...
    def reset(self, session_id: int) -> Session: ...
    def complete(self, session_id: int) -> Session: ...
    def calc_remaining(self, session: Session, now: datetime) -> int: ...
```

### 19.2 クライアントtick疑似コード
```js
function tick(){
  if(!state.session) return;
  const now = Date.now() - state.serverOffsetMs;
  const elapsed = (now - state.startTimeMs) - state.accumulatedPauseMs;
  const remaining = state.plannedDurationMs - elapsed;
  render(remaining);
  if(remaining <= 0 && !state.completedNotified){
    api.complete(state.session.id);
    state.completedNotified = true;
  }
}
```

## 20. まとめ
この文書は MVP 実装から将来拡張（WebSocket, 認証, PWA）までを見据えたレイヤ化と契約（API/サービスインターフェース）を定義し、精度・UX・保守性のバランスを最適化する。以降は Phase1 に沿ってスキャフォールドと初期実装へ進む。

---

このアーキテクチャにより、正確性・UX・拡張性のバランスを最適化し、段階的な機能追加が容易な構成となります。