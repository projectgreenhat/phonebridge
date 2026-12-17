package dev.phonebridge

import android.util.Log
import org.json.JSONObject
import java.io.BufferedReader
import java.io.BufferedWriter
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException

/** Newline-delimited JSON control channel (docs/ARCHITECTURE.md). One PC at a time. */
class ControlServer(private val svc: BridgeService) {
    @Volatile private var running = false
    private var server: ServerSocket? = null
    private val lock = Any()
    private var client: Socket? = null
    private var writer: BufferedWriter? = null

    fun start() {
        running = true
        server = acceptLoop("pb-control", CONTROL_PORT, { running }, ::handle)
    }

    fun stop() {
        running = false
        closeQuietly(server)
        synchronized(lock) { closeQuietly(client); client = null; writer = null }
    }

    private fun handle(s: Socket) {
        try {
            s.soTimeout = 5000
            val reader = BufferedReader(InputStreamReader(s.getInputStream(), Charsets.UTF_8))
            val hello = JSONObject(reader.readLine() ?: return closeQuietly(s))
            if (hello.optString("cmd") != "hello" || !svc.checkToken(hello.optString("token", null))) {
                Log.w(TAG, "control: rejected client (bad hello/token)")
                send(s, JSONObject().put("type", "error").put("msg", "auth"))
                return closeQuietly(s)
            }
            synchronized(lock) {
                closeQuietly(client)
                client = s
                writer = BufferedWriter(OutputStreamWriter(s.getOutputStream(), Charsets.UTF_8))
            }
            Log.i(TAG, "control: PC connected")
            svc.onPcConnected(true)
            sendState()
            s.soTimeout = 10_000 // PC pings every 2 s; silence means it is gone
            while (running) {
                val line = try { reader.readLine() } catch (e: SocketTimeoutException) { null } ?: break
                val msg = try { JSONObject(line) } catch (e: Exception) { continue }
                when (msg.optString("cmd")) {
                    "ping" -> sendTo(s, JSONObject().put("type", "pong"))
                    "set" -> {
                        if (msg.has("mic")) svc.setMic(msg.getBoolean("mic"))
                        if (msg.has("cam")) svc.setCam(msg.getBoolean("cam"))
                        if (msg.has("facing")) svc.setFacing(msg.getString("facing"))
                        if (msg.has("quality")) svc.setQuality(msg.getString("quality"))
                        if (msg.has("torch")) svc.setTorch(msg.getBoolean("torch"))
                        if (msg.has("zoom")) svc.setZoom(msg.getDouble("zoom").toFloat())
                        if (msg.has("micMode")) svc.setMicMode(msg.getString("micMode"))
                        if (msg.has("micDevice")) svc.setMicDevice(msg.getString("micDevice"))
                        if (msg.has("exposure")) svc.setExposure(msg.getInt("exposure"))
                    }
                }
            }
        } catch (e: Exception) {
            Log.i(TAG, "control: ${e.message}")
        } finally {
            val wasCurrent = synchronized(lock) {
                (client === s).also { if (it) { client = null; writer = null } }
            }
            closeQuietly(s)
            if (wasCurrent) { Log.i(TAG, "control: PC disconnected"); svc.onPcConnected(false) }
        }
    }

    fun sendState() {
        val st = svc.stateJson()
        synchronized(lock) {
            val w = writer ?: return
            try { w.write(st.toString()); w.write("\n"); w.flush() } catch (e: Exception) { closeQuietly(client) }
        }
    }

    private fun sendTo(s: Socket, o: JSONObject) = synchronized(lock) {
        if (client === s) try { writer?.apply { write(o.toString()); write("\n"); flush() } } catch (_: Exception) {}
    }

    private fun send(s: Socket, o: JSONObject) = try {
        s.getOutputStream().write((o.toString() + "\n").toByteArray()); s.getOutputStream().flush()
    } catch (_: Exception) {}
}
