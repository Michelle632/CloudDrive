# Keep NishDrop reflection targets intact when R8 minification is enabled.
-keep class me.naborajs.nsclouddrive.nishdrop.** { *; }
-keep class bridge.** { *; }
-dontwarn bridge.**
