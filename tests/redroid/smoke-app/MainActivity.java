package company.theagi.fleetsmoke;

import android.app.Activity;
import android.os.Bundle;
import android.widget.*;
import android.content.SharedPreferences;
import javax.net.ssl.HttpsURLConnection;
import java.net.URL;

/** Offline UI/persistence probe plus an HTTPS request without credentials. */
public class MainActivity extends Activity {
  public void onCreate(Bundle state) {
    super.onCreate(state);
    SharedPreferences prefs = getSharedPreferences("probe", MODE_PRIVATE);
    LinearLayout layout = new LinearLayout(this);
    layout.setOrientation(LinearLayout.VERTICAL);
    layout.setPadding(24, 64, 24, 24);
    TextView title = new TextView(this);
    title.setText("Redroid fleet validation");
    layout.addView(title);
    EditText input = new EditText(this);
    input.setSingleLine(true);
    input.setHint("Type a persistence marker");
    input.setText(prefs.getString("marker", ""));
    layout.addView(input);
    Button save = new Button(this);
    save.setText("Save marker");
    layout.addView(save);
    TextView saved = new TextView(this);
    saved.setText("Saved: " + prefs.getString("marker", ""));
    layout.addView(saved);
    save.setOnClickListener(v -> {
      prefs.edit().putString("marker", input.getText().toString()).commit();
      saved.setText("Saved: " + input.getText());
    });
    TextView network = new TextView(this);
    network.setText("HTTPS pending");
    layout.addView(network);
    setContentView(layout);
    new Thread(() -> {
      String result;
      try {
        HttpsURLConnection conn = (HttpsURLConnection) new URL("https://example.com").openConnection();
        conn.setConnectTimeout(15000);
        conn.setReadTimeout(15000);
        result = "HTTPS " + conn.getResponseCode();
        conn.disconnect();
      } catch (Exception e) { result = "HTTPS FAILED: " + e.getClass().getSimpleName(); }
      final String text = result;
      runOnUiThread(() -> network.setText(text));
    }).start();
  }
}
