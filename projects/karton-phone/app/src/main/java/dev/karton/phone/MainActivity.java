package dev.karton.phone;

import android.app.Activity;
import android.os.Bundle;
import android.content.Intent;
import android.provider.Settings;
import android.widget.*;

public final class MainActivity extends Activity {
    private TextView output;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(24, 48, 24, 24);
        TextView title = new TextView(this);
        title.setText("Karton Phone • проверка экрана\n\nПервый этап: проверить чтение Avito. Наблюдение включается на 60 секунд. Данные остаются в памяти приложения. ИИ пока не подключён.");
        layout.addView(title);
        add(layout, "1. Включить службу в настройках", () -> startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        add(layout, "2. Наблюдать и открыть Avito", () -> {
            ScreenService s = ScreenService.instance;
            if (s == null) { output.setText("Сначала включите службу Karton Phone в специальных возможностях Android."); return; }
            Intent launch = getPackageManager().getLaunchIntentForPackage("com.avito.android");
            if (launch == null) { output.setText("Приложение Avito не найдено."); return; }
            s.arm(); startActivity(launch);
        });
        add(layout, "3. Показать последний экран", this::refresh);
        add(layout, "Стоп и очистить", () -> { if (ScreenService.instance != null) ScreenService.instance.stop(); refresh(); });
        output = new TextView(this); output.setTextIsSelectable(true);
        ScrollView scroll = new ScrollView(this); scroll.addView(output);
        layout.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(layout); refresh();
    }
    @Override protected void onResume() { super.onResume(); if (output != null) refresh(); }
    private void refresh() { output.setText(ScreenService.instance == null ? "Служба отключена." : ScreenService.instance.snapshot()); }
    private void add(LinearLayout layout, String text, Runnable action) {
        Button button = new Button(this); button.setText(text);
        button.setOnClickListener(v -> action.run()); layout.addView(button);
    }
}
