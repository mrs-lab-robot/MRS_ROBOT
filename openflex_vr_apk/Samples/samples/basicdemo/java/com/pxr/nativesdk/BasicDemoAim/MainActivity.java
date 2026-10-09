package com.openfelx.vrpico.release;

import android.app.NativeActivity;
import android.graphics.SurfaceTexture;
import android.os.Bundle;
import android.util.Log;
import android.view.Surface;
import android.view.WindowManager;

/**
 * Custom NativeActivity for BasicDemo VR App
 */
public class MainActivity extends NativeActivity {
    private static final String TAG = "MainActivity";

    public SurfaceTexture createDecoderSurfaceTexture(int width, int height) {
        SurfaceTexture surfaceTexture = new SurfaceTexture(false);
        surfaceTexture.setDefaultBufferSize(width, height);
        Log.i(TAG, "Created detached decoder SurfaceTexture " + width + "x" + height);
        return surfaceTexture;
    }

    public Surface createSurfaceFromSurfaceTexture(SurfaceTexture surfaceTexture) {
        return new Surface(surfaceTexture);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Log.i(TAG, "✓ MainActivity created");

        // 保持屏幕常亮
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    @Override
    protected void onPause() {
        Log.i(TAG, "MainActivity onPause");
        super.onPause();
    }

    @Override
    protected void onResume() {
        Log.i(TAG, "MainActivity onResume");
        super.onResume();
    }

    @Override
    protected void onDestroy() {
        Log.i(TAG, "MainActivity onDestroy");
        super.onDestroy();
    }
}
