package com.innmex.urielomega;

import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;

/**
 * U.R.I.E.L. OMEGA integrado: el núcleo Python (omega/stmeo/uriel/webapp)
 * corre dentro de la APK vía Chaquopy y sirve la interfaz en
 * 127.0.0.1:8765; esta actividad la muestra en WebView.
 */
public class MainActivity extends Activity {
    private static final String URL = "http://127.0.0.1:8765";
    private WebView web;
    private LinearLayout offline;
    private LinearLayout setupBox;
    private volatile boolean serverStarted = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (!Python.isStarted()) {
            Python.start(new AndroidPlatform(this));
        }
        final String base = getFilesDir().getAbsolutePath();

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#0A0A0A"));

        TextView title = new TextView(this);
        title.setText("U.R.I.E.L. · OMEGA");
        title.setTextColor(Color.parseColor("#C9A227"));
        title.setTextSize(18);
        title.setGravity(Gravity.CENTER);
        title.setPadding(0, 28, 0, 20);
        root.addView(title);

        // Primer arranque: crear cuenta administradora Saul.
        setupBox = new LinearLayout(this);
        setupBox.setOrientation(LinearLayout.VERTICAL);
        setupBox.setPadding(40, 40, 40, 40);
        TextView setupMsg = new TextView(this);
        setupMsg.setText("Primer arranque integrado.\nCrea la contraseña de la cuenta administradora Saul.\nQueda solo en este teléfono.");
        setupMsg.setTextColor(Color.LTGRAY);
        setupMsg.setGravity(Gravity.CENTER);
        setupBox.addView(setupMsg);
        final EditText pass = new EditText(this);
        pass.setHint("Contraseña");
        pass.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        pass.setTextColor(Color.WHITE);
        pass.setHintTextColor(Color.GRAY);
        setupBox.addView(pass);
        Button create = goldButton("CREAR CUENTA E INICIAR");
        create.setOnClickListener(v -> {
            final String p = pass.getText().toString();
            if (p.length() < 8) {
                Toast.makeText(this, "Mínimo 8 caracteres", Toast.LENGTH_SHORT).show();
                return;
            }
            new Thread(() -> {
                try {
                    Python.getInstance().getModule("uriel_boot")
                            .callAttr("setup", base, p);
                    runOnUiThread(() -> {
                        setupBox.setVisibility(View.GONE);
                        startServer(base);
                    });
                } catch (Exception e) {
                    runOnUiThread(() -> Toast.makeText(this,
                            "Error: " + e.getMessage(), Toast.LENGTH_LONG).show());
                }
            }).start();
        });
        setupBox.addView(create);
        setupBox.setVisibility(View.GONE);
        root.addView(setupBox);

        offline = new LinearLayout(this);
        offline.setOrientation(LinearLayout.VERTICAL);
        offline.setPadding(40, 40, 40, 40);
        TextView msg = new TextView(this);
        msg.setText("Iniciando núcleo Python integrado…\nSi tarda, pulsa Reintentar.");
        msg.setTextColor(Color.LTGRAY);
        msg.setGravity(Gravity.CENTER);
        offline.addView(msg);
        Button retry = goldButton("REINTENTAR");
        retry.setOnClickListener(v -> load());
        offline.addView(retry);
        offline.setVisibility(View.GONE);
        root.addView(offline);

        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) {
                    web.setVisibility(View.GONE);
                    offline.setVisibility(View.VISIBLE);
                }
            }
            @Override
            public void onPageFinished(WebView view, String url) {
                offline.setVisibility(View.GONE);
                web.setVisibility(View.VISIBLE);
            }
        });
        root.addView(web, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);

        boolean initialized = new File(getFilesDir(), "uriel-state/state.sqlite3").exists();
        if (initialized) {
            startServer(base);
        } else {
            setupBox.setVisibility(View.VISIBLE);
            web.setVisibility(View.GONE);
        }
    }

    private Button goldButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextColor(Color.BLACK);
        b.setBackgroundColor(Color.parseColor("#C9A227"));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 140);
        lp.setMargins(0, 32, 0, 0);
        b.setLayoutParams(lp);
        return b;
    }

    private void startServer(final String base) {
        if (serverStarted) return;
        serverStarted = true;
        offline.setVisibility(View.VISIBLE);
        web.setVisibility(View.GONE);
        new Thread(() -> {
            try {
                PyObject boot = Python.getInstance().getModule("uriel_boot");
                boot.callAttr("serve", base);
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this,
                        "Servidor: " + e.getMessage(), Toast.LENGTH_LONG).show());
            }
        }).start();
        // Dar tiempo al servidor y cargar; el botón Reintentar cubre demoras.
        web.postDelayed(this::load, 2500);
    }

    private void load() {
        offline.setVisibility(View.GONE);
        web.setVisibility(View.VISIBLE);
        web.loadUrl(URL);
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }
}
