#include <stdbool.h>
#include <node_api.h>
#include <Security/Security.h>

// Loaded only in the one-shot reader, which uses the installed app executable.
// Its synchronous Keychain call runs on this thread with UI disabled throughout.
NAPI_MODULE_INIT() {
    if (SecKeychainSetUserInteractionAllowed(false) != errSecSuccess) {
        napi_throw_error(env, NULL, "Cannot disable Keychain interaction");
        return NULL;
    }
    return exports;
}
