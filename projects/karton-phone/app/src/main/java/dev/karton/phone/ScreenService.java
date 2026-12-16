package dev.karton.phone;

import android.accessibilityservice.AccessibilityService;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.graphics.Rect;
import org.json.JSONArray;
import org.json.JSONObject;

/** Stage 0: explicit, time-limited observation of Avito; no network or actions. */
public final class ScreenService extends AccessibilityService {
    public static volatile ScreenService instance;
    private long deadline;
    private String lastSnapshot = "Нет снимка. Включите наблюдение и откройте Avito.";
    private long capturedAt;

    @Override protected void onServiceConnected() { instance = this; }
    public void arm() {
        deadline = SystemClock.elapsedRealtime() + 60000;
        lastSnapshot = "Ожидаю экран Avito (60 секунд).";
        capturedAt = 0;
    }
    public void stop() { deadline = 0; lastSnapshot = "Наблюдение остановлено; снимок очищен."; capturedAt = 0; }
    public String snapshot() {
        return "Возраст снимка: " + (capturedAt == 0 ? "—" : (SystemClock.elapsedRealtime()-capturedAt)/1000 + " с") + "\n" + lastSnapshot;
    }
    @Override public void onAccessibilityEvent(AccessibilityEvent event) {
        if (SystemClock.elapsedRealtime() >= deadline) return;
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return;
        try {
            if (!"com.avito.android".contentEquals(root.getPackageName() == null ? "" : root.getPackageName())) return;
            JSONArray nodes = new JSONArray();
            walk(root, nodes, 0);
            JSONObject state = new JSONObject();
            state.put("package", "com.avito.android");
            state.put("nodes", nodes);
            lastSnapshot = state.toString(2);
            capturedAt = SystemClock.elapsedRealtime();
        } catch (Exception e) { lastSnapshot = "Не удалось прочитать экран: " + e.getClass().getSimpleName(); }
        finally { root.recycle(); }
    }
    private void walk(AccessibilityNodeInfo node, JSONArray out, int depth) throws Exception {
        if (depth > 30 || out.length() >= 400) return;
        if (node.isVisibleToUser()) {
            Rect b = new Rect(); node.getBoundsInScreen(b);
            JSONObject item = new JSONObject();
            item.put("id", node.getViewIdResourceName());
            item.put("text", node.isPassword() ? "[скрыто]" : string(node.getText()));
            item.put("description", node.isPassword() ? "[скрыто]" : string(node.getContentDescription()));
            item.put("clickable", node.isClickable());
            item.put("editable", node.isEditable());
            item.put("bounds", new JSONArray(new int[]{b.left, b.top, b.right, b.bottom}));
            out.put(item);
        }
        for (int i=0; i<node.getChildCount() && out.length()<400; i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child != null) { try { walk(child, out, depth+1); } finally { child.recycle(); } }
        }
    }
    private String string(CharSequence s) { return s == null ? "" : s.toString(); }
    @Override public void onInterrupt() { stop(); }
    @Override public void onDestroy() { stop(); instance = null; super.onDestroy(); }
}
