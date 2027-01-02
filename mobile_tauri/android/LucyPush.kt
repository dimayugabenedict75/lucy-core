package com.lucy.core.mobile

// Plan V9 O: her approval cards as notifications with Approve and Decline. The push holds only a card number and a
// one-time token; the text is fetched from Lucy over Tailscale, with this phone's sign-in.
// add_permissions.ps1 copies this file into the Android project.

import android.app.KeyguardManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.webkit.CookieManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

object LucyCards {
  private const val CHANNEL = "lucy_cards"
  private const val NOTE = 1
  private fun prefs(context: Context) = context.getSharedPreferences("lucy", Context.MODE_PRIVATE)

  /** Called by the window: keeps the address of the Lucy that is signed in. */
  fun remember(context: Context, page: String?) {
    val url = page?.let { Uri.parse(it) } ?: return
    if (url.scheme != "https" || url.host == "tauri.localhost") return
    val origin = "https://" + url.encodedAuthority
    val signedIn = CookieManager.getInstance().getCookie(origin)?.contains("lucy_session=") == true
    if (signedIn) prefs(context).edit().putString("base", origin).apply()
  }

  /** (status, body); status 0 = Lucy could not be reached. */
  fun ask(context: Context, id: String, token: String, decision: String?): Pair<Int, String> {
    val base = prefs(context).getString("base", null) ?: return 401 to ""
    var connection: HttpURLConnection? = null
    return try {
      val c = URL("$base/api/safety/phone/${Uri.encode(id)}").openConnection() as HttpURLConnection
      connection = c
      c.connectTimeout = 5000
      c.readTimeout = 5000
      c.instanceFollowRedirects = false
      c.setRequestProperty("Cookie", CookieManager.getInstance().getCookie(base) ?: "")
      c.setRequestProperty("X-Card-Token", token)
      if (decision != null) {
        c.requestMethod = "POST"
        c.doOutput = true
        c.setRequestProperty("Content-Type", "application/json")
        c.outputStream.use { it.write(JSONObject().put("decision", decision).toString().toByteArray()) }
      }
      val status = c.responseCode
      val body = if (status == 200) c.inputStream.bufferedReader().use { it.readText() } else ""
      status to body
    } catch (e: Exception) {
      0 to ""
    } finally {
      connection?.disconnect()
    }
  }

  fun clear(context: Context, id: String) = NotificationManagerCompat.from(context).cancel(id, NOTE)

  fun show(context: Context, id: String, token: String, text: String, approve: Boolean, decline: Boolean, seconds: Long) {
    if (Build.VERSION.SDK_INT >= 26) {
      context.getSystemService(NotificationManager::class.java).createNotificationChannel(
        NotificationChannel(CHANNEL, "Approvals", NotificationManager.IMPORTANCE_HIGH))
    }
    val open = PendingIntent.getActivity(context, 0, Intent(context, MainActivity::class.java),
      PendingIntent.FLAG_IMMUTABLE)
    val note = NotificationCompat.Builder(context, CHANNEL)
      .setSmallIcon(android.R.drawable.ic_dialog_alert)
      .setContentTitle("Lucy is asking")
      .setContentText(text)
      .setStyle(NotificationCompat.BigTextStyle().bigText(text))
      .setPriority(NotificationCompat.PRIORITY_HIGH)
      .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
      .setContentIntent(open)
      .setOnlyAlertOnce(true)
      .setTimeoutAfter(seconds * 1000)

    fun button(label: String, decision: String, needsUnlock: Boolean) {
      val intent = Intent(context, LucyAnswerReceiver::class.java)
        .setData(Uri.parse("lucy-card://$id/$decision"))
        .putExtra("id", id).putExtra("token", token).putExtra("decision", decision)
        .putExtra("text", text).putExtra("approve", approve).putExtra("until", System.currentTimeMillis() + seconds * 1000)
      val pending = PendingIntent.getBroadcast(context, 0, intent,
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
      note.addAction(NotificationCompat.Action.Builder(0, label, pending)
        .setAuthenticationRequired(needsUnlock).build())
    }
    if (approve) button("Approve", "approve", true)
    if (decline) button("Decline", "deny", false)
    try {
      NotificationManagerCompat.from(context).notify(id, NOTE, note.build())
    } catch (e: SecurityException) {
      // notifications are not allowed for Lucy
    }
  }
}

class LucyMessagingService : FirebaseMessagingService() {
  override fun onMessageReceived(message: RemoteMessage) {
    val id = message.data["id"] ?: return
    if (message.data["kind"] == "clear") {
      LucyCards.clear(this, id)
      return
    }
    if (message.data["kind"] != "card") return
    val token = message.data["token"] ?: return
    val (status, body) = LucyCards.ask(this, id, token, null)
    val card = if (status == 200) try { JSONObject(body) } catch (e: Exception) { null } else null
    if (card != null) {
      val complete = card.optBoolean("complete")
      val pin = card.optBoolean("pin_required")
      val hint = if (!complete) "\n(Open Lucy to read all of it and approve.)"
        else if (pin) "\n(Open Lucy to approve with your PIN.)" else ""
      LucyCards.show(this, id, token, card.optString("text") + hint, complete && !pin, true,
        card.optLong("seconds", 600))
    } else if (status != 404) {                        // 404 = already answered
      val why = if (status == 401 || status == 403) "Open Lucy and sign in." else "Your PC could not be reached."
      LucyCards.show(this, id, token, "Lucy is waiting for an answer. $why", false, false, 600)
    }
  }
}

class LucyAnswerReceiver : BroadcastReceiver() {
  override fun onReceive(context: Context, intent: Intent) {
    val id = intent.getStringExtra("id") ?: return
    val token = intent.getStringExtra("token") ?: return
    val decision = intent.getStringExtra("decision") ?: return
    val text = intent.getStringExtra("text") ?: ""
    val approve = intent.getBooleanExtra("approve", false)
    val left = (intent.getLongExtra("until", 0) - System.currentTimeMillis()) / 1000
    fun again(problem: String) =
      LucyCards.show(context, id, token, "$problem\n$text", approve, true, maxOf(left, 30))
    val keyguard = context.getSystemService(KeyguardManager::class.java)
    if (decision == "approve" && Build.VERSION.SDK_INT >= 23 && keyguard.isDeviceLocked) {
      again("Unlock your phone, then tap Approve.")
      return
    }
    val pending = goAsync()
    Thread {
      try {
        when (LucyCards.ask(context, id, token, decision).first) {
          200, 404 -> LucyCards.clear(context, id)
          401, 403, 409 -> again("Open Lucy to answer this one.")
          else -> again("That didn't reach your PC. Try again.")
        }
      } finally {
        pending.finish()
      }
    }.start()
  }
}
