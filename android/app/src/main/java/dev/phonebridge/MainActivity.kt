package dev.phonebridge

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.view.Gravity
import android.widget.Button
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView

/** Two switches and a status line. All state lives in BridgeService; this only mirrors it. */
class MainActivity : Activity() {
    private lateinit var status: TextView
    private lateinit var micSw: Switch
    private lateinit var camSw: Switch
    private lateinit var flashSw: Switch
    private lateinit var hqSw: Switch
    private lateinit var flipBtn: Button
    private lateinit var battBtn: Button
    private var updating = false
    private val listener: () -> Unit = { render() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (20 * resources.displayMetrics.density).toInt()
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(pad, pad, pad, pad) }

        root.addView(TextView(this).apply { text = "PhoneBridge"; textSize = 26f; typeface = Typeface.DEFAULT_BOLD })
        status = TextView(this).apply { textSize = 15f; setPadding(0, pad / 2, 0, pad) }
        root.addView(status)

        micSw = Switch(this).apply { text = "Microphone"; textSize = 20f; setPadding(0, pad / 2, 0, pad / 2) }
        camSw = Switch(this).apply { text = "Camera"; textSize = 20f; setPadding(0, pad / 2, 0, pad / 2) }
        root.addView(micSw); root.addView(camSw)
        micSw.setOnCheckedChangeListener { _, on -> if (!updating) BridgeService.instance?.setMic(on) }
        camSw.setOnCheckedChangeListener { _, on -> if (!updating) BridgeService.instance?.setCam(on) }

        flashSw = Switch(this).apply { text = "Flash"; textSize = 20f; setPadding(0, pad / 2, 0, pad / 2) }
        hqSw = Switch(this).apply { text = "High quality (1080p)"; textSize = 20f; setPadding(0, pad / 2, 0, pad / 2) }
        root.addView(flashSw); root.addView(hqSw)
        flashSw.setOnCheckedChangeListener { _, on -> if (!updating) BridgeService.instance?.setTorch(on) }
        hqSw.setOnCheckedChangeListener { _, on -> if (!updating) BridgeService.instance?.setQuality(if (on) "1080p" else "720p") }

        flipBtn = Button(this).apply {
            setOnClickListener { BridgeService.instance?.let { it.setFacing(if (it.facing == "front") "back" else "front") } }
        }
        root.addView(flipBtn)

        battBtn = Button(this).apply {
            text = "Allow running in background (recommended on MIUI)"
            setOnClickListener { askBatteryExemption() }
        }
        root.addView(battBtn)

        root.addView(Button(this).apply {
            text = "Quit PhoneBridge"
            setOnClickListener {
                startService(Intent(this@MainActivity, BridgeService::class.java).setAction(BridgeService.ACTION_STOP))
                finish()
            }
        })
        root.addView(TextView(this).apply {
            textSize = 13f; gravity = Gravity.START; setPadding(0, pad, 0, 0)
            text = "Works over the USB cable only (USB debugging). Nothing is sent over Wi-Fi or the internet. " +
                "The camera turns on only while the Camera switch is on."
        })
        setContentView(root)

        requestPerms()
        BridgeService.start(this)
    }

    override fun onResume() {
        super.onResume()
        BridgeService.listeners.add(listener)
        render()
        // The service may not exist yet right after start(); render again shortly.
        status.postDelayed({ render() }, 500)
    }

    override fun onPause() {
        BridgeService.listeners.remove(listener)
        super.onPause()
    }

    private fun render() {
        val s = BridgeService.instance
        updating = true
        micSw.isChecked = s?.micOn == true
        camSw.isChecked = s?.camOn == true
        flashSw.isChecked = s?.torch == true
        hqSw.isChecked = s?.quality != "720p"
        updating = false
        flashSw.isEnabled = s != null && s.camOn && s.torchAvailable()
        hqSw.isEnabled = s != null
        micSw.isEnabled = s != null; camSw.isEnabled = s != null
        flipBtn.text = "Camera: ${if (s?.facing == "front") "front" else "back"} (tap to switch)"
        val pm = getSystemService(POWER_SERVICE) as PowerManager
        battBtn.visibility = if (pm.isIgnoringBatteryOptimizations(packageName)) android.view.View.GONE else android.view.View.VISIBLE
        status.text = buildString {
            append(if (s == null) "Starting…" else if (s.pcConnected) "● Connected to PC" else "○ Waiting for PC (plug in USB)")
            if (!hasPerm(Manifest.permission.RECORD_AUDIO)) append("\nMicrophone permission needed")
            if (!hasPerm(Manifest.permission.CAMERA)) append("\nCamera permission needed")
            s?.lastError?.let { append("\n⚠ $it") }
        }
    }

    private fun hasPerm(p: String) = checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED

    private fun requestPerms() {
        val want = mutableListOf(Manifest.permission.RECORD_AUDIO, Manifest.permission.CAMERA)
        if (Build.VERSION.SDK_INT >= 33) want += Manifest.permission.POST_NOTIFICATIONS
        val missing = want.filter { !hasPerm(it) }
        if (missing.isNotEmpty()) requestPermissions(missing.toTypedArray(), 1)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        BridgeService.start(this) // refresh foreground-service types now that permissions exist
        render()
    }

    @Suppress("BatteryLife") // a streaming mic/webcam is the documented use case for this exemption
    private fun askBatteryExemption() {
        try {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
    }
}
