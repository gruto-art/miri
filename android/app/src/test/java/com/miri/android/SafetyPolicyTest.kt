package com.miri.android

import com.miri.android.SafetyPolicy.Level
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SafetyPolicyTest {
    private fun tap(s: String) = SafetyPolicy.classifyTap(s).level
    private fun sh(s: String) = SafetyPolicy.classifyShell(s).level
    private fun type(t: String, pwd: Boolean = false, info: String = "") = SafetyPolicy.classifyType(t, pwd, info).level

    // ---------------- taps
    @Test fun tapSendHebrewNeedsConfirm() { assertEquals(Level.CONFIRM, tap("שלח")) }
    @Test fun tapSendWithPrefixNeedsConfirm() { assertEquals(Level.CONFIRM, tap("ושלחי הודעה")) }
    @Test fun tapSendEnglishNeedsConfirm() { assertEquals(Level.CONFIRM, tap("Send")) }
    @Test fun tapSendViewIdNeedsConfirm() { assertEquals(Level.CONFIRM, tap("send")) }
    @Test fun tapPayNeedsConfirm() { assertEquals(Level.CONFIRM, tap("לתשלום")) }
    @Test fun tapPayEnglishNeedsConfirm() { assertEquals(Level.CONFIRM, tap("Pay now")) }
    @Test fun tapBuyNeedsConfirm() { assertEquals(Level.CONFIRM, tap("Buy")) }
    @Test fun tapOrderNeedsConfirm() { assertEquals(Level.CONFIRM, tap("Place order")) }
    @Test fun tapHebrewOrderNeedsConfirm() { assertEquals(Level.CONFIRM, tap("הזמנה")) }
    @Test fun tapDeleteNeedsConfirm() { assertEquals(Level.CONFIRM, tap("מחק")) }
    @Test fun tapDeleteEnglishNeedsConfirm() { assertEquals(Level.CONFIRM, tap("Delete for everyone")) }
    @Test fun tapUninstallNeedsConfirm() { assertEquals(Level.CONFIRM, tap("הסרת התקנה")) }
    @Test fun tapInstallNeedsConfirm() { assertEquals(Level.CONFIRM, tap("Install")) }
    @Test fun tapCallNeedsConfirm() { assertEquals(Level.CONFIRM, tap("התקשר")) }
    @Test fun tapDialNeedsConfirm() { assertEquals(Level.CONFIRM, tap("חייג")) }
    @Test fun tapCallEnglishNeedsConfirm() { assertEquals(Level.CONFIRM, tap("Voice call")) }
    @Test fun tapPublishNeedsConfirm() { assertEquals(Level.CONFIRM, tap("פרסם")) }
    @Test fun tapConfirmPurchaseNeedsConfirm() { assertEquals(Level.CONFIRM, tap("Confirm purchase")) }
    @Test fun tapOrdinaryAllowed() { assertEquals(Level.ALLOW, tap("הגדרות")) }
    @Test fun tapChatAllowed() { assertEquals(Level.ALLOW, tap("אמא")) }
    @Test fun tapSearchAllowed() { assertEquals(Level.ALLOW, tap("Search")) }
    @Test fun tapBorderNotOrder() { assertEquals(Level.ALLOW, tap("Border color")) }
    @Test fun tapCallsTabNotCall() { assertEquals(Level.ALLOW, tap("Calls")) }
    @Test fun tapEmptyAllowed() { assertEquals(Level.ALLOW, tap("")) }

    // ---------------- typing
    @Test fun typePasswordBlocked() { assertEquals(Level.BLOCK, type("hunter2", pwd = true)) }
    @Test fun typeCardNumberBlocked() { assertEquals(Level.BLOCK, type(validCard())) }
    @Test fun typeCardNumberWithDashesBlocked() { assertEquals(Level.BLOCK, type("4111-1111-1111-1111")) }
    @Test fun typeOtpBlocked() { assertEquals(Level.BLOCK, type("123456", info = "otp_code")) }
    @Test fun typeHebrewCodeFieldBlocked() { assertEquals(Level.BLOCK, type("4821", info = "הזן קוד אימות")) }
    @Test fun typeCvvBlocked() { assertEquals(Level.BLOCK, type("123", info = "CVV")) }
    @Test fun typeNormalTextAllowed() { assertEquals(Level.ALLOW, type("מה שלומך?")) }
    @Test fun typeNumberInNormalFieldAllowed() { assertEquals(Level.ALLOW, type("12", info = "quantity")) }
    @Test fun typePhoneNumberAllowed() { assertEquals(Level.ALLOW, type("0501234567", info = "search")) }
    @Test fun luhnRejectsRandomDigits() { assertFalse(SafetyPolicy.looksLikeCardNumber("1234567890123")) }
    @Test fun luhnAcceptsTestCard() { assertTrue(SafetyPolicy.looksLikeCardNumber("4111111111111111")) }

    private fun validCard() = "4111 1111 1111 1111"

    // ---------------- enter
    @Test fun enterInSearchAllowed() { assertEquals(Level.ALLOW, SafetyPolicy.classifyEnter("com.android.chrome:id/url_bar search").level) }
    @Test fun enterInChatNeedsConfirm() { assertEquals(Level.CONFIRM, SafetyPolicy.classifyEnter("com.whatsapp:id/entry הקלד הודעה").level) }

    // ---------------- shell: blocked
    @Test fun suBlocked() { assertEquals(Level.BLOCK, sh("su -c id")) }
    @Test fun suInChainBlocked() { assertEquals(Level.BLOCK, sh("ls && su")) }
    @Test fun rmRfSdcardBlocked() { assertEquals(Level.BLOCK, sh("rm -rf /sdcard")) }
    @Test fun rmRfRootBlocked() { assertEquals(Level.BLOCK, sh("rm -rf /")) }
    @Test fun rmRfStorageEmulatedBlocked() { assertEquals(Level.BLOCK, sh("rm -rf /storage/emulated/0/")) }
    @Test fun rmRfStarBlocked() { assertEquals(Level.BLOCK, sh("cd /sdcard; rm -rf *")) }
    @Test fun factoryResetBlocked() { assertEquals(Level.BLOCK, sh("am broadcast -a android.intent.action.FACTORY_RESET")) }
    @Test fun masterClearBlocked() { assertEquals(Level.BLOCK, sh("am broadcast -a android.intent.action.MASTER_CLEAR")) }
    @Test fun wipeBlocked() { assertEquals(Level.BLOCK, sh("recovery --wipe_data")) }
    @Test fun rebootRecoveryBlocked() { assertEquals(Level.BLOCK, sh("reboot recovery")) }
    @Test fun rebootBootloaderBlocked() { assertEquals(Level.BLOCK, sh("svc power reboot bootloader")) }
    @Test fun ddToBlockDeviceBlocked() { assertEquals(Level.BLOCK, sh("dd if=/dev/zero of=/dev/block/sda")) }
    @Test fun cardInInputTextBlocked() { assertEquals(Level.BLOCK, sh("input text 4111111111111111")) }

    // ---------------- shell: confirm
    @Test fun pmUninstallConfirm() { assertEquals(Level.CONFIRM, sh("pm uninstall com.example")) }
    @Test fun pmDisableConfirm() { assertEquals(Level.CONFIRM, sh("pm disable-user com.example")) }
    @Test fun pmClearConfirm() { assertEquals(Level.CONFIRM, sh("pm clear com.example")) }
    @Test fun settingsPutConfirm() { assertEquals(Level.CONFIRM, sh("settings put system screen_brightness 200")) }
    @Test fun forceStopConfirm() { assertEquals(Level.CONFIRM, sh("am force-stop com.whatsapp")) }
    @Test fun rmFileConfirm() { assertEquals(Level.CONFIRM, sh("rm /sdcard/Download/a.txt")) }
    @Test fun mvConfirm() { assertEquals(Level.CONFIRM, sh("mv a b")) }
    @Test fun rebootConfirm() { assertEquals(Level.CONFIRM, sh("reboot")) }
    @Test fun svcConfirm() { assertEquals(Level.CONFIRM, sh("svc wifi disable")) }
    @Test fun wmSizeChangeConfirm() { assertEquals(Level.CONFIRM, sh("wm size 720x1280")) }
    @Test fun inputTapConfirm() { assertEquals(Level.CONFIRM, sh("input tap 500 1800")) }
    @Test fun inputEnterConfirm() { assertEquals(Level.CONFIRM, sh("input keyevent ENTER")) }
    @Test fun callIntentConfirm() { assertEquals(Level.CONFIRM, sh("am start -a android.intent.action.CALL -d tel:0501234567")) }
    @Test fun redirectToFileConfirm() { assertEquals(Level.CONFIRM, sh("echo hi > /sdcard/x.txt")) }
    @Test fun commandSubstitutionConfirm() { assertEquals(Level.CONFIRM, sh("echo $(id)")) }
    @Test fun unknownCommandConfirm() { assertEquals(Level.CONFIRM, sh("frobnicate --all")) }
    @Test fun catSecretConfirm() { assertEquals(Level.CONFIRM, sh("cat /data/data/com.x/shared_prefs/a.xml")) }
    @Test fun readOnlyThenWriteConfirm() { assertEquals(Level.CONFIRM, sh("ls; pm uninstall com.x")) }

    // ---------------- shell: allowed (read-only)
    @Test fun lsAllowed() { assertEquals(Level.ALLOW, sh("ls -la /sdcard")) }
    @Test fun getpropAllowed() { assertEquals(Level.ALLOW, sh("getprop ro.product.model")) }
    @Test fun dumpsysBatteryAllowed() { assertEquals(Level.ALLOW, sh("dumpsys battery")) }
    @Test fun dumpsysWifiAllowed() { assertEquals(Level.ALLOW, sh("dumpsys wifi | grep -i ssid")) }
    @Test fun pmListAllowed() { assertEquals(Level.ALLOW, sh("pm list packages -3")) }
    @Test fun settingsGetAllowed() { assertEquals(Level.ALLOW, sh("settings get system screen_brightness")) }
    @Test fun catNormalAllowed() { assertEquals(Level.ALLOW, sh("cat /proc/cpuinfo")) }
    @Test fun devNullRedirectAllowed() { assertEquals(Level.ALLOW, sh("ls /sdcard 2>/dev/null")) }
    @Test fun stderrToStdoutAllowed() { assertEquals(Level.ALLOW, sh("dumpsys battery 2>&1 | head -5")) }
    @Test fun inputBackAllowed() { assertEquals(Level.ALLOW, sh("input keyevent KEYCODE_BACK")) }
    @Test fun amStartAppAllowed() { assertEquals(Level.ALLOW, sh("am start -n com.android.settings/.Settings")) }
    @Test fun wmSizeReadAllowed() { assertEquals(Level.ALLOW, sh("wm size")) }
    @Test fun emptyBlocked() { assertEquals(Level.BLOCK, sh("   ")) }

    @Test fun splitHandlesOperators() {
        assertEquals(listOf("ls", "grep a", "echo b", "id"), SafetyPolicy.splitCommands("ls | grep a && echo b; id"))
    }
}
