package dev.phonebridge

import android.annotation.SuppressLint
import android.content.Context
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.graphics.Rect
import android.hardware.camera2.CaptureRequest
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.util.Range
import android.util.Size
import android.view.OrientationEventListener
import android.view.Surface
import java.io.BufferedOutputStream
import java.io.DataOutputStream
import java.net.ServerSocket
import java.net.Socket

/**
 * Camera2 -> hardware H.264 encoder -> one PC client. The camera is opened only while the camera
 * switch is on and closed as soon as it turns off (the whole point: mic-only must not heat the phone).
 */
class CamStreamer(private val svc: BridgeService) {
    companion object {
        const val FLAG_KEY = 1
        const val FLAG_CONFIG = 2
        val SIZE_1080 = Size(1920, 1080)
        val SIZE_720 = Size(1280, 720)
        const val FPS = 30
        const val MAX_ZOOM_CAP = 8f
    }

    private val thread = HandlerThread("pb-cam").apply { start() }
    private val handler = Handler(thread.looper)
    private val camMgr = svc.getSystemService(Context.CAMERA_SERVICE) as CameraManager

    @Volatile private var running = false
    private var server: ServerSocket? = null

    // Camera/codec state: touched only on [handler]'s thread, except the drain thread reads `codec`.
    private var device: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    @Volatile private var codec: MediaCodec? = null
    private var inputSurface: Surface? = null
    private var drainThread: Thread? = null

    @Volatile var size: Size = SIZE_1080; private set
    @Volatile var sensorRotation = 0; private set

    // Characteristics of the current facing's camera (read without opening it).
    @Volatile var maxZoom = 1f; private set
    @Volatile var exposureMin = 0; private set
    @Volatile var exposureMax = 0; private set
    @Volatile var flashAvailable = false; private set
    @Volatile private var activeArray: Rect? = null
    @Volatile private var nrHighQuality = false
    @Volatile private var edgeHighQuality = false
    @Volatile private var fpsTarget: Range<Int> = Range(FPS, FPS)

    /** How the phone is held: 0/90/180/270 (Android definition). Kept across camera restarts. */
    @Volatile var orientation = 0; private set
    private val orientationListener = object : OrientationEventListener(svc) {
        override fun onOrientationChanged(a: Int) {
            if (a == ORIENTATION_UNKNOWN) return
            val cand = ((a + 45) / 90 * 90) % 360
            if (cand == orientation) return
            val d = Math.abs(a - cand).let { minOf(it, 360 - it) }
            if (d <= 30) { orientation = cand; svc.onCamFormat() }
        }
    }

    // Client state: guarded by [lock].
    private val lock = Any()
    private var client: Socket? = null
    private var out: DataOutputStream? = null
    @Volatile private var codecConfig: ByteArray? = null

    fun start() {
        running = true
        server = acceptLoop("pb-video", VIDEO_PORT, { running }) { s ->
            if (!readStreamToken(s, svc.token) || !svc.camOn) { closeQuietly(s); return@acceptLoop }
            synchronized(lock) {
                closeQuietly(client)
                client = s
                out = DataOutputStream(BufferedOutputStream(s.getOutputStream(), 1 shl 16)).also { o ->
                    try {
                        o.write("PBVI".toByteArray()); o.writeInt(size.width); o.writeInt(size.height); o.writeInt(FPS)
                        codecConfig?.let { writePacket(o, 0, FLAG_CONFIG, it) }
                        o.flush()
                    } catch (e: Exception) { closeClientLocked() }
                }
            }
            requestKeyFrame()
            Log.i(TAG, "cam: PC connected")
        }
    }

    /** Re-applies zoom/exposure/torch from service state without restarting the camera. */
    fun applySettings() = handler.post { applyRequest() }

    /** Reads characteristics for [facing] (does not open the camera). */
    fun loadCharacteristics(facing: String) {
        try {
            val id = pickCamera(facing) ?: return
            readCharacteristics(camMgr.getCameraCharacteristics(id))
        } catch (e: Exception) { Log.w(TAG, "cam: characteristics failed: ${e.message}") }
    }

    private fun readCharacteristics(ch: CameraCharacteristics) {
        sensorRotation = ch.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 0
        maxZoom = minOf(MAX_ZOOM_CAP, maxOf(1f, ch.get(CameraCharacteristics.SCALER_AVAILABLE_MAX_DIGITAL_ZOOM) ?: 1f))
        val r = ch.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE)
        exposureMin = r?.lower ?: 0; exposureMax = r?.upper ?: 0
        flashAvailable = ch.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
        activeArray = ch.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE)
        nrHighQuality = ch.get(CameraCharacteristics.NOISE_REDUCTION_AVAILABLE_NOISE_REDUCTION_MODES)
            ?.contains(CaptureRequest.NOISE_REDUCTION_MODE_HIGH_QUALITY) == true
        edgeHighQuality = ch.get(CameraCharacteristics.EDGE_AVAILABLE_EDGE_MODES)
            ?.contains(CaptureRequest.EDGE_MODE_HIGH_QUALITY) == true
        fpsTarget = fpsRange(ch)
    }

    fun setEnabled(on: Boolean) = handler.post { if (on) open() else close() }

    /** Re-open with the new facing if the camera is running. */
    fun restart() = handler.post { if (device != null || codec != null) { close(); open() } }

    fun stop() {
        running = false
        closeQuietly(server)
        handler.post { close(); thread.quitSafely() }
    }

    // ---- camera + encoder ----------------------------------------------------------------

    @SuppressLint("MissingPermission") // BridgeService checks CAMERA before camOn can become true
    private fun open() {
        if (device != null) return
        try {
            val id = pickCamera(svc.facing) ?: run { svc.reportError("No ${svc.facing} camera"); return }
            val ch = camMgr.getCameraCharacteristics(id)
            readCharacteristics(ch)
            val hq = svc.quality == "1080p"
            size = pickSize(ch, if (hq) SIZE_1080 else SIZE_720)
            val bitrate = if (hq) 8_000_000 else 4_000_000
            fun format(profile: Boolean) = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, size.width, size.height).apply {
                setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
                setInteger(MediaFormat.KEY_BIT_RATE, bitrate)
                setInteger(MediaFormat.KEY_FRAME_RATE, FPS)
                setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
                if (profile) {
                    setInteger(MediaFormat.KEY_PROFILE, MediaCodecInfo.CodecProfileLevel.AVCProfileHigh)
                    setInteger(MediaFormat.KEY_LEVEL, MediaCodecInfo.CodecProfileLevel.AVCLevel41)
                }
            }
            var c = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
            try {
                c.configure(format(true), null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            } catch (e: Exception) {
                Log.w(TAG, "cam: High profile rejected (${e.message}), retrying without")
                try { c.release() } catch (_: Exception) {}
                c = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
                c.configure(format(false), null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            }
            inputSurface = c.createInputSurface()
            c.start()
            codec = c
            codecConfig = null
            startDrain(c)
            orientationListener.enable()
            svc.onCamFormat()
            Log.i(TAG, "cam: opening $id ${size.width}x${size.height} rot=$sensorRotation")
            camMgr.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(cd: CameraDevice) {
                    if (codec == null) { cd.close(); return } // switched off meanwhile
                    device = cd
                    startSession(cd)
                }
                override fun onDisconnected(cd: CameraDevice) { Log.w(TAG, "cam: disconnected"); cd.close(); if (device === cd) device = null }
                override fun onError(cd: CameraDevice, error: Int) {
                    Log.e(TAG, "cam: error $error"); cd.close(); if (device === cd) device = null
                    svc.reportError("Camera error $error (in use by another app?)")
                }
            }, handler)
        } catch (e: Exception) {
            Log.e(TAG, "cam: open failed", e); svc.reportError("Camera failed: ${e.message}"); close()
        }
    }

    @Suppress("DEPRECATION") // createCaptureSession(List) is the API-26-compatible form
    private fun startSession(cd: CameraDevice) {
        val surf = inputSurface ?: return
        cd.createCaptureSession(listOf(surf), object : CameraCaptureSession.StateCallback() {
            override fun onConfigured(s: CameraCaptureSession) {
                if (device !== cd) { s.close(); return }
                session = s
                applyRequest()
            }
            override fun onConfigureFailed(s: CameraCaptureSession) {
                Log.e(TAG, "cam: session config failed"); svc.reportError("Camera session failed")
            }
        }, handler)
    }

    /** (Re)builds the repeating request from current service state. Handler thread only. */
    private fun applyRequest() {
        val cd = device ?: return
        val s = session ?: return
        val surf = inputSurface ?: return
        try {
            val b = cd.createCaptureRequest(CameraDevice.TEMPLATE_RECORD)
            b.addTarget(surf)
            b.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, fpsTarget)
            b.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO)
            b.set(CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE, CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE_OFF)
            b.set(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION, svc.exposure)
            val zoom = svc.zoom
            val a = activeArray
            if (zoom > 1.0f && a != null) {
                val w = (a.width() / zoom).toInt(); val h = (a.height() / zoom).toInt()
                val l = a.left + (a.width() - w) / 2; val t = a.top + (a.height() - h) / 2
                b.set(CaptureRequest.SCALER_CROP_REGION, Rect(l, t, l + w, t + h))
            }
            b.set(CaptureRequest.FLASH_MODE, if (svc.torch) CaptureRequest.FLASH_MODE_TORCH else CaptureRequest.FLASH_MODE_OFF)
            if (nrHighQuality) b.set(CaptureRequest.NOISE_REDUCTION_MODE, CaptureRequest.NOISE_REDUCTION_MODE_HIGH_QUALITY)
            if (edgeHighQuality) b.set(CaptureRequest.EDGE_MODE, CaptureRequest.EDGE_MODE_HIGH_QUALITY)
            s.setRepeatingRequest(b.build(), null, handler)
            Log.i(TAG, "cam: request zoom=$zoom exp=${svc.exposure} torch=${svc.torch}")
        } catch (e: Exception) { Log.e(TAG, "cam: repeating request failed", e) }
    }

    private fun close() {
        orientationListener.disable()
        try { session?.close() } catch (_: Exception) {}
        session = null
        try { device?.close() } catch (_: Exception) {}
        device = null
        val c = codec
        codec = null
        drainThread?.interrupt(); drainThread?.join(500); drainThread = null
        try { c?.stop() } catch (_: Exception) {}
        try { c?.release() } catch (_: Exception) {}
        inputSurface?.release(); inputSurface = null
        codecConfig = null
        synchronized(lock) { closeClientLocked() } // PC sees end of stream
        Log.i(TAG, "cam: closed")
    }

    private fun startDrain(c: MediaCodec) {
        drainThread = Thread({
            val info = MediaCodec.BufferInfo()
            while (codec === c && !Thread.currentThread().isInterrupted) {
                val idx = try { c.dequeueOutputBuffer(info, 20_000) } catch (e: Exception) { break }
                if (idx < 0) continue
                try {
                    val buf = c.getOutputBuffer(idx)
                    if (buf != null && info.size > 0) {
                        val data = ByteArray(info.size)
                        buf.position(info.offset); buf.limit(info.offset + info.size); buf.get(data)
                        var flags = 0
                        if (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0) { flags = FLAG_CONFIG; codecConfig = data }
                        if (info.flags and MediaCodec.BUFFER_FLAG_KEY_FRAME != 0) flags = flags or FLAG_KEY
                        send(info.presentationTimeUs, flags, data)
                    }
                    c.releaseOutputBuffer(idx, false)
                } catch (e: Exception) { break }
            }
        }, "pb-cam-drain").apply { isDaemon = true; start() }
    }

    private fun send(pts: Long, flags: Int, data: ByteArray) = synchronized(lock) {
        val o = out ?: return@synchronized
        try { writePacket(o, pts, flags, data); o.flush() } catch (e: Exception) { closeClientLocked() }
    }

    private fun writePacket(o: DataOutputStream, pts: Long, flags: Int, data: ByteArray) {
        o.writeLong(pts); o.writeInt(flags); o.writeInt(data.size); o.write(data)
    }

    private fun closeClientLocked() { closeQuietly(client); client = null; out = null }

    private fun requestKeyFrame() {
        try { codec?.setParameters(Bundle().apply { putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0) }) } catch (_: Exception) {}
    }

    // ---- selection helpers ---------------------------------------------------------------

    private fun pickCamera(facing: String): String? {
        val want = if (facing == "front") CameraCharacteristics.LENS_FACING_FRONT else CameraCharacteristics.LENS_FACING_BACK
        return camMgr.cameraIdList.firstOrNull { camMgr.getCameraCharacteristics(it).get(CameraCharacteristics.LENS_FACING) == want }
            ?: camMgr.cameraIdList.firstOrNull()
    }

    private fun pickSize(ch: CameraCharacteristics, want: Size): Size {
        val map = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP) ?: return want
        val sizes = map.getOutputSizes(MediaCodec::class.java) ?: return want
        if (sizes.any { it == want }) return want
        // Largest 16:9 not larger than the wanted width, else the smallest size above 640 wide.
        return sizes.filter { it.width <= want.width && it.width * 9 == it.height * 16 }.maxByOrNull { it.width }
            ?: sizes.filter { it.width >= 640 }.minByOrNull { it.width * it.height } ?: sizes.first()
    }

    private fun fpsRange(ch: CameraCharacteristics): Range<Int> {
        val ranges = ch.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES) ?: return Range(FPS, FPS)
        return ranges.firstOrNull { it.lower == FPS && it.upper == FPS }
            ?: ranges.filter { it.upper == FPS }.maxByOrNull { it.lower }
            ?: ranges.maxByOrNull { it.upper }!!
    }
}
