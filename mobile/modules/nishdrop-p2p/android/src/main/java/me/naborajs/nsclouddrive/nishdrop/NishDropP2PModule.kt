package me.naborajs.nsclouddrive.nishdrop

import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.modules.core.DeviceEventManagerModule
import java.lang.reflect.InvocationTargetException
import java.lang.reflect.Proxy
import java.util.concurrent.Executors

/**
 * Thin black-box wrapper over the external `nishdrop-core.aar` (`core/bridge`).
 *
 * Uses reflection so the Android app compiles cleanly even when `nishdrop-core.aar`
 * has not yet been dropped into `android/libs/nishdrop-core.aar`. Once the AAR is
 * present, all calls delegate directly to the public gomobile contract:
 *   - Bridge.newSession(configJSON, listener)
 *   - Bridge.newSessionManager(defaultConfigJSON, maxConcurrent, listener)
 *   - session.sendFiles / receiveFiles / requestFiles / acceptFiles / rejectTransfer / sendChat / setMaxSpeed / pause / resume / cancel / statsJSON
 *   - manager.startSend / startReceive / startRequest / acceptFiles / rejectTransfer / sendChat / setMaxSpeed / setMaxConcurrent / pause / resume / cancel / cancelAll / listSessionsJSON / probeJSON
 */
class NishDropP2PModule(
  private val reactContext: ReactApplicationContext
) : ReactContextBaseJavaModule(reactContext) {

  private var activeSession: Any? = null
  private var sessionManager: Any? = null
  private val probeExecutor = Executors.newSingleThreadExecutor()

  override fun getName(): String = "NishDropP2P"

  private fun unwrapError(t: Throwable): Throwable =
    if (t is InvocationTargetException && t.cause != null) t.cause!! else t

  private fun createListenerProxy(listenerCls: Class<*>, emitEvents: Boolean): Any =
    Proxy.newProxyInstance(
      listenerCls.classLoader,
      arrayOf(listenerCls)
    ) { proxy, method, args ->
      when (method.name) {
        "onEvent" -> {
          if (emitEvents && args != null && args.isNotEmpty()) {
            emitEvent(args[0]?.toString() ?: "{}")
          }
          null
        }
        "hashCode" -> System.identityHashCode(proxy)
        "equals" -> proxy === (args?.firstOrNull())
        "toString" -> "NishDropEventListenerProxy"
        else -> null
      }
    }

  override fun invalidate() {
    try {
      activeSession?.let { it.javaClass.getMethod("cancel").invoke(it) }
    } catch (_: Throwable) { }
    activeSession = null
    try {
      sessionManager?.let { it.javaClass.getMethod("cancelAll").invoke(it) }
    } catch (_: Throwable) { }
    sessionManager = null
    probeExecutor.shutdownNow()
    super.invalidate()
  }

  private fun findBridgeClass(): Class<*>? = try {
    Class.forName("bridge.Bridge")
  } catch (_: Throwable) {
    null
  }

  private fun emitEvent(eventJson: String) {
    try {
      val params = Arguments.createMap().apply {
        putString("eventJSON", eventJson)
      }
      reactContext
        .getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
        .emit("NishDropP2PEvent", params)
    } catch (_: Throwable) {
      // Ignore if JS bridge is tearing down
    }
  }

  @ReactMethod
  fun addListener(eventName: String) {
    // Required by React Native NativeEventEmitter
  }

  @ReactMethod
  fun removeListeners(count: Double) {
    // Required by React Native NativeEventEmitter
  }

  @ReactMethod
  fun isAarAvailable(promise: Promise) {
    promise.resolve(findBridgeClass() != null)
  }

  @ReactMethod
  fun newSession(configJSON: String, promise: Promise) {
    try {
      val bridgeCls = findBridgeClass()
        ?: run {
          promise.reject("NISHDROP_AAR_MISSING", "nishdrop-core.aar is not bundled in this build.")
          return
        }
      // Cancel any existing session before replacing to avoid leaked native handles.
      activeSession?.let { prev ->
        try {
          prev.javaClass.getMethod("cancel").invoke(prev)
        } catch (_: Throwable) {
          // ignore
        }
        activeSession = null
      }
      val listenerCls = Class.forName("bridge.EventListener")
      val listenerProxy = createListenerProxy(listenerCls, emitEvents = true)
      val newSessionMethod = bridgeCls.getMethod("newSession", String::class.java, listenerCls)
      activeSession = newSessionMethod.invoke(null, configJSON, listenerProxy)
      promise.resolve(true)
    } catch (t: Throwable) {
      val root = unwrapError(t)
      promise.reject("NISHDROP_SESSION_ERR", root.message ?: "Failed to create NishDrop session.", root)
    }
  }

  @ReactMethod
  fun sendFiles(filesJSON: String, promise: Promise) {
    invokeSession("sendFiles", arrayOf(String::class.java), arrayOf(filesJSON), promise)
  }

  @ReactMethod
  fun receiveFiles(codeOrUrl: String, outputDir: String, promise: Promise) {
    invokeSession(
      "receiveFiles",
      arrayOf(String::class.java, String::class.java),
      arrayOf(codeOrUrl, outputDir),
      promise
    )
  }

  @ReactMethod
  fun requestFiles(outputDir: String, promise: Promise) {
    invokeSession("requestFiles", arrayOf(String::class.java), arrayOf(outputDir), promise)
  }

  @ReactMethod
  fun acceptFiles(fileIdsJSON: String, resumeOffsetsJSON: String, promise: Promise) {
    invokeSession(
      "acceptFiles",
      arrayOf(String::class.java, String::class.java),
      arrayOf(fileIdsJSON, resumeOffsetsJSON),
      promise
    )
  }

  @ReactMethod
  fun rejectTransfer(reason: String, promise: Promise) {
    invokeSession("rejectTransfer", arrayOf(String::class.java), arrayOf(reason), promise)
  }

  @ReactMethod
  fun sendChat(text: String, promise: Promise) {
    invokeSession("sendChat", arrayOf(String::class.java), arrayOf(text), promise)
  }

  @ReactMethod
  fun setMaxSpeed(bytesPerSec: Double, promise: Promise) {
    if (!bytesPerSec.isFinite() || bytesPerSec < 0.0) {
      promise.reject("NISHDROP_ARG_ERR", "maxSpeedBytesPerSec must be a finite non-negative number.")
      return
    }
    invokeSession("setMaxSpeed", arrayOf(Long::class.javaPrimitiveType!!), arrayOf(bytesPerSec.toLong()), promise)
  }

  @ReactMethod
  fun pause(promise: Promise) {
    invokeSession("pause", emptyArray(), emptyArray(), promise)
  }

  @ReactMethod
  fun resume(promise: Promise) {
    invokeSession("resume", emptyArray(), emptyArray(), promise)
  }

  @ReactMethod
  fun cancel(promise: Promise) {
    invokeSession("cancel", emptyArray(), emptyArray(), promise)
    activeSession = null
  }

  @ReactMethod
  fun initManager(defaultConfigJSON: String, maxConcurrent: Double, promise: Promise) {
    if (!maxConcurrent.isFinite() || maxConcurrent < 1.0) {
      promise.reject("NISHDROP_ARG_ERR", "maxConcurrent must be a finite number >= 1.")
      return
    }
    try {
      val bridgeCls = findBridgeClass()
        ?: run {
          promise.reject("NISHDROP_AAR_MISSING", "nishdrop-core.aar is not bundled in this build.")
          return
        }
      sessionManager?.let { prev ->
        try {
          prev.javaClass.getMethod("cancelAll").invoke(prev)
        } catch (_: Throwable) {
          // ignore
        }
        sessionManager = null
      }
      val listenerCls = Class.forName("bridge.EventListener")
      val listenerProxy = createListenerProxy(listenerCls, emitEvents = true)
      val m = bridgeCls.getMethod("newSessionManager", String::class.java, Long::class.javaPrimitiveType!!, listenerCls)
      sessionManager = m.invoke(null, defaultConfigJSON, maxConcurrent.toLong(), listenerProxy)
      promise.resolve(true)
    } catch (t: Throwable) {
      val root = unwrapError(t)
      promise.reject("NISHDROP_MGR_ERR", root.message ?: "Failed to initialize NishDrop SessionManager.", root)
    }
  }

  @ReactMethod
  fun probeJSON(overrideConfigJSON: String, promise: Promise) {
    val existingMgr = sessionManager
    probeExecutor.execute {
      try {
        if (existingMgr != null) {
          val m = existingMgr.javaClass.getMethod("probeJSON", String::class.java)
          val res = m.invoke(existingMgr, overrideConfigJSON)?.toString() ?: "{}"
          promise.resolve(res)
          return@execute
        }
        val bridgeCls = findBridgeClass()
          ?: run {
            promise.reject("NISHDROP_AAR_MISSING", "nishdrop-core.aar is not bundled in this build.")
            return@execute
          }
        val listenerCls = Class.forName("bridge.EventListener")
        val noop = createListenerProxy(listenerCls, emitEvents = false)
        val mNew = bridgeCls.getMethod("newSessionManager", String::class.java, Long::class.javaPrimitiveType!!, listenerCls)
        val tempMgr = mNew.invoke(null, overrideConfigJSON, 1L, noop)
          ?: run {
            promise.reject("NISHDROP_PROBE_ERR", "newSessionManager returned null.")
            return@execute
          }
        val mProbe = tempMgr.javaClass.getMethod("probeJSON", String::class.java)
        promise.resolve(mProbe.invoke(tempMgr, overrideConfigJSON)?.toString() ?: "{}")
      } catch (t: Throwable) {
        val root = unwrapError(t)
        promise.reject("NISHDROP_PROBE_ERR", root.message ?: "Failed calling probeJSON.", root)
      }
    }
  }

  @ReactMethod
  fun listSessionsJSON(promise: Promise) {
    val mgr = sessionManager
      ?: run {
        promise.resolve("{\"active\":0,\"maxConcurrent\":4,\"sessions\":[]}")
        return
      }
    try {
      val m = mgr.javaClass.getMethod("listSessionsJSON")
      promise.resolve(m.invoke(mgr)?.toString() ?: "{\"active\":0,\"sessions\":[]}")
    } catch (t: Throwable) {
      promise.reject("NISHDROP_LIST_ERR", t.message ?: "Failed calling listSessionsJSON.", t)
    }
  }

  @ReactMethod
  fun cancelAll(promise: Promise) {
    var cancelledAny = false
    activeSession?.let { sess ->
      try {
        sess.javaClass.getMethod("cancel").invoke(sess)
        cancelledAny = true
      } catch (_: Throwable) {
        // ignore
      }
      activeSession = null
    }
    sessionManager?.let { mgr ->
      try {
        mgr.javaClass.getMethod("cancelAll").invoke(mgr)
        cancelledAny = true
      } catch (t: Throwable) {
        val root = unwrapError(t)
        promise.reject("NISHDROP_CANCEL_ALL_ERR", root.message ?: "Failed calling cancelAll.", root)
        return
      }
    }
    promise.resolve(cancelledAny)
  }

  private fun invokeSession(
    methodName: String,
    paramTypes: Array<Class<*>>,
    args: Array<Any>,
    promise: Promise
  ) {
    try {
      val sess = activeSession
        ?: run {
          promise.reject("NISHDROP_NO_SESSION", "No active NishDrop session.")
          return
        }
      val m = sess.javaClass.getMethod(methodName, *paramTypes)
      m.invoke(sess, *args)
      promise.resolve(true)
    } catch (t: Throwable) {
      promise.reject("NISHDROP_CALL_ERR", t.message ?: "Failed calling $methodName.", t)
    }
  }
}
