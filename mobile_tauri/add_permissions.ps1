# Prepares the generated Android project: microphone permissions, and keeping the app out from under the phone's
# status bar, navigation bar and keyboard. Run after "cargo tauri android init" (safe to run again).
$main = Join-Path $PSScriptRoot 'gen\android\app\src\main'
$manifest = Join-Path $main 'AndroidManifest.xml'
if (-not (Test-Path $manifest)) { Write-Host "Run 'cargo tauri android init' first."; exit 1 }
$text = Get-Content $manifest -Raw
foreach ($name in 'RECORD_AUDIO', 'MODIFY_AUDIO_SETTINGS') {
    if ($text -notmatch "android\.permission\.$name") {
        $text = $text -replace '(\s*)<application', "`$1<uses-permission android:name=`"android.permission.$name`" />`$1<application"
    }
}
Set-Content $manifest $text -Encoding utf8

# Notifications (plan V8 P2): only when google-services.json from your Firebase project is beside this script.
$imports = ''; $start = ''; $members = ''
$firebase = Join-Path $PSScriptRoot 'google-services.json'
if (Test-Path $firebase) {
    $android = Join-Path $PSScriptRoot 'gen\android'
    Copy-Item $firebase (Join-Path $android 'app\google-services.json') -Force

    $rootGradle = Join-Path $android 'build.gradle.kts'
    $g = Get-Content $rootGradle -Raw
    if ($g -notmatch 'google-services') {
        $g = $g -replace '(buildscript\s*\{[\s\S]*?dependencies\s*\{)', "`$1`n        classpath(`"com.google.gms:google-services:4.4.2`")"
        Set-Content $rootGradle $g -Encoding utf8
    }
    $appGradle = Join-Path $android 'app\build.gradle.kts'
    $g = Get-Content $appGradle -Raw
    if ($g -notmatch 'firebase-messaging') {
        $g += "`napply(plugin = `"com.google.gms.google-services`")`ndependencies {`n    implementation(platform(`"com.google.firebase:firebase-bom:33.7.0`"))`n    implementation(`"com.google.firebase:firebase-messaging`")`n}`n"
        Set-Content $appGradle $g -Encoding utf8
    }
    $text = Get-Content $manifest -Raw
    if ($text -notmatch 'POST_NOTIFICATIONS') {
        $text = $text -replace '(\s*)<application', "`$1<uses-permission android:name=`"android.permission.POST_NOTIFICATIONS`" />`$1<application"
        Set-Content $manifest $text -Encoding utf8
    }
    # Approve / Decline on the notification (plan V9 O): our own receiver for her approval cards
    $package = (Get-ChildItem (Join-Path $main 'java') -Recurse -Filter MainActivity.kt | Select-Object -First 1).DirectoryName
    Copy-Item (Join-Path $PSScriptRoot 'android\LucyPush.kt') (Join-Path $package 'LucyPush.kt') -Force
    $text = Get-Content $manifest -Raw
    if ($text -notmatch 'LucyMessagingService') {
        $parts = '    <service android:name=".LucyMessagingService" android:exported="false">' + "`n" +
                 '            <intent-filter><action android:name="com.google.firebase.MESSAGING_EVENT" /></intent-filter>' + "`n" +
                 '        </service>' + "`n" +
                 '        <receiver android:name=".LucyAnswerReceiver" android:exported="false" />' + "`n" +
                 '    </application>'
        $text = $text.Replace('</application>', $parts)
        Set-Content $manifest $text -Encoding utf8
    }

    $imports = "import android.os.Build`nimport android.webkit.CookieManager`nimport android.webkit.WebView`nimport com.google.firebase.messaging.FirebaseMessaging"
    $members = @"
  private var page: WebView? = null
  override fun onWebViewCreate(webView: WebView) { page = webView }
  override fun onPause() {
    LucyCards.remember(this, page?.url)
    CookieManager.getInstance().flush()
    super.onPause()
  }
"@
    $start = @"
    if (Build.VERSION.SDK_INT >= 33) requestPermissions(arrayOf("android.permission.POST_NOTIFICATIONS"), 4101)
    FirebaseMessaging.getInstance().subscribeToTopic("lucy")
"@
    Write-Host "Notifications are switched on."
} else {
    Write-Host "No google-services.json here: building without notifications."
}

$activity = Get-ChildItem (Join-Path $main 'java') -Recurse -Filter MainActivity.kt | Select-Object -First 1
if (-not $activity) { Write-Host "MainActivity.kt not found."; exit 1 }
$package = (Get-Content $activity.FullName | Where-Object { $_ -match '^package ' } | Select-Object -First 1)
$code = @"
$package

import android.graphics.Color
import android.os.Bundle
import android.view.View
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
$imports

class MainActivity : TauriActivity() {
$members
  override fun onCreate(savedInstanceState: Bundle?) {
    enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
    super.onCreate(savedInstanceState)
$start
    val content = findViewById<View>(android.R.id.content)
    content.setBackgroundColor(Color.parseColor("#0F0F12"))
    ViewCompat.setOnApplyWindowInsetsListener(content) { view, insets ->
      val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or
        WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
      view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
      WindowInsetsCompat.CONSUMED
    }
  }
}
"@
[IO.File]::WriteAllText($activity.FullName, $code)
Write-Host "Android project is ready."
