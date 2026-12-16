package io.github.bmfrench89.soa;

import android.app.Presentation;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.os.Bundle;
import android.view.Display;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Locale;

/**
 * In-process dual-screen companion presentation for Display 4 ("Screen-2", 1240x1080)
 * on the AYN Thor (docs/specs/android-dual-screen.md, L12i).
 *
 * <p>Uses FLAG_NOT_FOCUSABLE | FLAG_NOT_TOUCH_MODAL | FLAG_LAYOUT_IN_SCREEN plus
 * immersive WindowInsetsController so bottom-screen taps never steal gamepad focus
 * from SoaActivity on Display 0.
 */
public final class SoaCompanionPresentation extends Presentation {

    private static final int SNAP_BYTES = 1192;
    private static final int SNAP_MAGIC = 0x534F4143;
    private static final int SNAP_ABI = 2;
    private static final int MAX_MOD_CLAIMS = 12;

    private static final int CMD_TURBO_TOGGLE = 1;
    private static final int CMD_CYCLE_ENCOUNTERS = 3;
    private static final int CMD_SAVENOW = 4;
    private static final int CMD_MENU_TOGGLE = 5;
    private static final int CMD_SWAP_STONE = 6;

    private CompanionView mView;

    public SoaCompanionPresentation(Context context, Display display) {
        super(context, display);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Window w = getWindow();
        if (w != null) {
            w.requestFeature(Window.FEATURE_NO_TITLE);
            w.addFlags(WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                    | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
                    | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN);
            w.setDecorFitsSystemWindows(false);
        }
        mView = new CompanionView(getContext());
        setContentView(mView);
        if (w != null) {
            WindowInsetsController ic = w.getInsetsController();
            if (ic != null) {
                ic.hide(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                ic.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            }
        }
    }

    public void setActive(boolean active) {
        if (mView != null) {
            mView.setPolling(active);
        }
    }

    private static final class CompanionView extends View {

        private static final int TAB_AUTO = 0;
        private static final int TAB_SKY = 1;
        private static final int TAB_BATTLE = 2;
        private static final int TAB_SHIP = 3;
        private static final int TAB_LOG = 4;
        private static final String[] TAB_LABELS = {"AUTO", "SKY / MAP", "BATTLE", "SHIP", "LOG"};

        private static final String[] STONE_NAMES = {"GRN", "RED", "PRP", "BLU", "YEL", "SLV"};
        private static final int[] STONE_COLORS = {
                0xFF38B86D, 0xFFE05252, 0xFFA855F7, 0xFF3B82F6, 0xFFEAB308, 0xFFCBD5E1
        };
        private static final String[] CHAR_NAMES = {"Vyse", "Aika", "Fina", "Drachma", "Enrique", "Gilder"};

        // Brass & Navy Palette
        private static final int BG = 0xFF0A1222;
        private static final int CARD = 0xFF131F36;
        private static final int CARD_ALT = 0xFF192844;
        private static final int BRASS = 0xFFC89B3C;
        private static final int BRASS_DIM = 0xFF6B5320;
        private static final int TEXT_MAIN = 0xFFF2ECD9;
        private static final int TEXT_MUTED = 0xFF93A3BC;
        private static final int HP_GREEN = 0xFF2EC476;
        private static final int MP_BLUE = 0xFF3B9EFF;
        private static final int SP_GOLD = 0xFFF5B731;
        private static final int ENEMY_RED = 0xFFD94A4A;

        private final ByteBuffer mBuf = ByteBuffer.allocateDirect(SNAP_BYTES).order(ByteOrder.LITTLE_ENDIAN);
        private final Paint mPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint mText = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF mTmpRect = new RectF();

        private final RectF[] mTabRects = new RectF[5];
        private final RectF[] mDeckRects = new RectF[4];
        private final RectF[] mPartyStoneRects = new RectF[4];

        // Snapshot cache (zero per-frame allocation)
        private boolean mHasSnap;
        private int mFrameCounter;
        private int mModCount;
        private int mScene;
        private int mFieldState;
        private int mMapNum;
        private int mSkyMode;
        private int mMapLetter;
        private boolean mEventLocked;
        private boolean mTurboActive;
        private boolean mMenuOpen;
        private int mEncounterMult;
        private boolean mFlag1087;
        private boolean mScriptBusy;
        private final int[] mActiveParty = new int[4];
        private int mChams;
        private int mAbirikChams;
        private int mCupilForm;
        private int mDiscoveries;
        private int mGold;
        private int mRating;
        private int mChestsOpened;
        private int mChestsTotal;
        private int mClaimsCount;
        private final int[] mStoryB = new int[5];

        private final int[] mPartyHp = new int[6];
        private final int[] mPartyHpMax = new int[6];
        private final int[] mPartyMp = new int[6];
        private final int[] mPartyMpMax = new int[6];
        private final int[] mPartyLevel = new int[6];
        private final int[] mPartyStone = new int[6];
        private final boolean[] mPartyPresent = new boolean[6];

        private final byte[] mWorldVisited = new byte[24];
        private final byte[] mKmapBits = new byte[32];

        private int mBattlePhase;
        private int mBattleRound;
        private int mOrderCursor;
        private int mActingSlot;
        private boolean mBattleValid;
        private int mSpCur;
        private int mSpRem;
        private int mSpMax;
        private final int[] mTurnOrder = new int[12];

        private final boolean[] mActPresent = new boolean[12];
        private final boolean[] mActAlive = new boolean[12];
        private final int[] mActStone = new int[12];
        private final int[] mActMp = new int[12];
        private final int[] mActMpMax = new int[12];
        private final int[] mActId = new int[12];
        private final int[] mActHp = new int[12];
        private final int[] mActHpMax = new int[12];
        private final int[] mActStatus = new int[12];
        private final int[][] mActElem = new int[12][6];

        private int mShipHp;
        private int mShipMaxHp;
        private int mEnemyShipHp;
        private int mEnemyShipMaxHp;
        private int mShipSp;
        private int mShipSpMax;
        private int mShipSpRegen;
        private boolean mShipValid;

        // L12i-2: Dungeon kmap, Per-Room Chests, Crew, Bounties & Mod Quests
        private int mKmapFlagBase;
        private int mKmapCellsExplored;
        private boolean mHasKmap;
        private int mAreaChestsOpened;
        private int mAreaChestsTotal;
        private int mCrewMask;
        private int mCrewCount;
        private int mBountiesClaimed;
        private final int[] mBounties = new int[8];
        private int mActiveClaimsCount;
        private final String[] mClaimModIds = new String[MAX_MOD_CLAIMS];
        private final String[] mClaimNames = new String[MAX_MOD_CLAIMS];
        private final int[] mClaimFlagIds = new int[MAX_MOD_CLAIMS];
        private final boolean[] mClaimStates = new boolean[MAX_MOD_CLAIMS];
        private final byte[] mTmpAscii = new byte[24];

        private int mSelectedTab = TAB_AUTO;
        private boolean mPolling = true;
        private String mToast = "";
        private long mToastUntilMs;

        private final Runnable mTick = new Runnable() {
            @Override
            public void run() {
                if (!mPolling) {
                    return;
                }
                pollSnapshot();
                invalidate();
                postDelayed(this, 33);
            }
        };

        CompanionView(Context ctx) {
            super(ctx);
            for (int i = 0; i < mTabRects.length; i++) {
                mTabRects[i] = new RectF();
            }
            for (int i = 0; i < mDeckRects.length; i++) {
                mDeckRects[i] = new RectF();
            }
            for (int i = 0; i < mPartyStoneRects.length; i++) {
                mPartyStoneRects[i] = new RectF();
            }
            mText.setTypeface(Typeface.create(Typeface.SANS_SERIF, Typeface.NORMAL));
        }

        @Override
        protected void onAttachedToWindow() {
            super.onAttachedToWindow();
            removeCallbacks(mTick);
            if (mPolling) {
                post(mTick);
            }
        }

        @Override
        protected void onDetachedFromWindow() {
            removeCallbacks(mTick);
            super.onDetachedFromWindow();
        }

        void setPolling(boolean active) {
            if (mPolling == active) {
                return;
            }
            mPolling = active;
            removeCallbacks(mTick);
            if (active && isAttachedToWindow()) {
                post(mTick);
            }
        }

        private void pollSnapshot() {
            mBuf.clear();
            if (!SoaActivity.nativeReadCompanionSnapshot(mBuf)) {
                return;
            }
            int magic = mBuf.getInt(0);
            int abi = mBuf.getInt(4);
            int seq = mBuf.getInt(8);
            int size = mBuf.getInt(12);
            if (magic != SNAP_MAGIC || abi != SNAP_ABI || size < SNAP_BYTES || (seq & 1) != 0) {
                return;
            }
            mHasSnap = true;
            mFrameCounter = mBuf.getInt(16);
            mModCount = mBuf.getInt(20);
            mScene = mBuf.getInt(24);
            mFieldState = mBuf.getInt(28);
            mMapNum = mBuf.getInt(32);
            mSkyMode = mBuf.getInt(36);
            mMapLetter = mBuf.get(40) & 0xFF;
            mEventLocked = mBuf.get(41) != 0;
            mTurboActive = mBuf.get(42) != 0;
            mMenuOpen = mBuf.get(43) != 0;
            mEncounterMult = mBuf.get(44);
            mFlag1087 = mBuf.get(45) != 0;
            mScriptBusy = mBuf.get(46) != 0;
            for (int i = 0; i < 4; i++) {
                mActiveParty[i] = mBuf.get(47 + i) & 0xFF;
            }
            mChams = mBuf.get(51) & 0xFF;
            mAbirikChams = mBuf.get(52) & 0xFF;
            mCupilForm = mBuf.get(53) & 0xFF;
            mDiscoveries = mBuf.get(54) & 0xFF;
            mGold = mBuf.getInt(56);
            mRating = mBuf.getInt(60);
            mChestsOpened = mBuf.getShort(64) & 0xFFFF;
            mChestsTotal = mBuf.getShort(66) & 0xFFFF;
            mClaimsCount = mBuf.getShort(68) & 0xFFFF;
            for (int i = 0; i < 5; i++) {
                mStoryB[i] = mBuf.get(70 + i) & 0xFF;
            }
            for (int i = 0; i < 6; i++) {
                int base = 76 + i * 12;
                mPartyHp[i] = mBuf.getShort(base);
                mPartyHpMax[i] = mBuf.getShort(base + 2);
                mPartyMp[i] = mBuf.get(base + 4) & 0xFF;
                mPartyMpMax[i] = mBuf.get(base + 5) & 0xFF;
                mPartyLevel[i] = mBuf.get(base + 6) & 0xFF;
                mPartyStone[i] = mBuf.get(base + 7) & 0xFF;
                mPartyPresent[i] = mBuf.get(base + 8) != 0;
            }
            mBuf.position(148);
            mBuf.get(mWorldVisited, 0, 24);
            mBuf.get(mKmapBits, 0, 32);

            mBattlePhase = mBuf.getInt(204);
            mBattleRound = mBuf.get(208) & 0xFF;
            mOrderCursor = mBuf.get(209) & 0xFF;
            mActingSlot = mBuf.get(210) & 0xFF;
            mBattleValid = mBuf.get(211) != 0;
            mSpCur = mBuf.getShort(212);
            mSpRem = mBuf.getShort(214);
            mSpMax = mBuf.getShort(216);
            for (int i = 0; i < 12; i++) {
                mTurnOrder[i] = mBuf.get(218 + i);
            }
            for (int i = 0; i < 12; i++) {
                int base = 232 + i * 32;
                mActPresent[i] = mBuf.get(base) != 0;
                mActAlive[i] = mBuf.get(base + 1) != 0;
                mActStone[i] = mBuf.get(base + 2) & 0xFF;
                mActMp[i] = mBuf.get(base + 3) & 0xFF;
                mActId[i] = mBuf.getShort(base + 4);
                mActMpMax[i] = mBuf.get(base + 6) & 0xFF;
                mActHp[i] = mBuf.getInt(base + 8);
                mActHpMax[i] = mBuf.getInt(base + 12);
                mActStatus[i] = mBuf.getInt(base + 16);
                for (int k = 0; k < 6; k++) {
                    mActElem[i][k] = mBuf.getShort(base + 20 + k * 2);
                }
            }
            mShipHp = mBuf.getInt(616);
            mShipMaxHp = mBuf.getInt(620);
            mEnemyShipHp = mBuf.getInt(624);
            mEnemyShipMaxHp = mBuf.getInt(628);
            mShipSp = mBuf.getShort(632);
            mShipSpMax = mBuf.getShort(634);
            mShipSpRegen = mBuf.getShort(636);
            mShipValid = mBuf.get(638) != 0;

            mKmapFlagBase = mBuf.getShort(640) & 0xFFFF;
            mKmapCellsExplored = mBuf.getShort(642) & 0xFFFF;
            mHasKmap = mBuf.get(644) != 0;
            mAreaChestsOpened = mBuf.get(645) & 0xFF;
            mAreaChestsTotal = mBuf.get(646) & 0xFF;
            mCrewMask = mBuf.getInt(648);
            mCrewCount = mBuf.get(652) & 0xFF;
            mBountiesClaimed = mBuf.get(653) & 0xFF;
            for (int i = 0; i < 8; i++) {
                mBounties[i] = mBuf.get(654 + i) & 0xFF;
            }
            mActiveClaimsCount = Math.min(MAX_MOD_CLAIMS, mBuf.get(662) & 0xFF);
            for (int i = 0; i < mActiveClaimsCount; i++) {
                int base = 664 + i * 44;
                int flagId = mBuf.getShort(base + 40) & 0xFFFF;
                mClaimStates[i] = mBuf.get(base + 42) != 0;
                if (mClaimFlagIds[i] != flagId || mClaimModIds[i] == null || mClaimNames[i] == null) {
                    mClaimFlagIds[i] = flagId;
                    mClaimModIds[i] = readAscii(base, 16);
                    mClaimNames[i] = readAscii(base + 16, 24);
                }
            }
        }

        private String readAscii(int offset, int maxLen) {
            int len = 0;
            while (len < maxLen) {
                byte b = mBuf.get(offset + len);
                if (b == 0) {
                    break;
                }
                mTmpAscii[len++] = b;
            }
            return new String(mTmpAscii, 0, len, java.nio.charset.StandardCharsets.US_ASCII);
        }

        private int resolvedTab() {
            if (mSelectedTab != TAB_AUTO) {
                return mSelectedTab;
            }
            if (!mHasSnap || (mScene != 6 && mScene != 7)) {
                return TAB_AUTO;
            }
            if (mScene == 7) {
                return TAB_BATTLE;
            }
            if (mMapNum >= 500) {
                return TAB_SHIP;
            }
            return TAB_SKY;
        }

        @Override
        protected void onDraw(Canvas canvas) {
            int w = getWidth();
            int h = getHeight();
            if (w <= 0 || h <= 0) {
                return;
            }
            canvas.drawColor(BG);

            float pad = w * 0.018f;
            float headerH = h * 0.125f;
            float deckH = h * 0.155f;
            float centerTop = headerH + pad * 0.6f;
            float centerBottom = h - deckH - pad * 0.8f;

            drawHeader(canvas, pad, pad * 0.5f, w - pad, headerH);
            drawCenter(canvas, pad, centerTop, w - pad, centerBottom);
            drawTouchDeck(canvas, pad, h - deckH - pad * 0.3f, w - pad, h - pad * 0.4f);
        }

        private void drawHeader(Canvas c, float l, float t, float r, float b) {
            mTmpRect.set(l, t, r, b);
            mPaint.setStyle(Paint.Style.FILL);
            mPaint.setColor(CARD);
            c.drawRoundRect(mTmpRect, 14f, 14f, mPaint);
            mPaint.setStyle(Paint.Style.STROKE);
            mPaint.setStrokeWidth(2f);
            mPaint.setColor(mEventLocked ? 0xFFB45309 : BRASS_DIM);
            c.drawRoundRect(mTmpRect, 14f, 14f, mPaint);

            float cy = (t + b) * 0.5f;
            String mode = modeLabel();
            mText.setTextSize((b - t) * 0.25f);
            mText.setFakeBoldText(true);
            mText.setColor(BRASS);
            c.drawText(mode, l + 20f, cy - (b - t) * 0.08f, mText);

            mText.setFakeBoldText(false);
            mText.setTextSize((b - t) * 0.20f);
            mText.setColor(TEXT_MAIN);
            String stats = String.format(Locale.US, "GOLD %,d   |   RATING %d   |   MODS %d%s",
                    mGold, mRating, mModCount, mEventLocked ? "   |   EVENT LOCKED" : "");
            c.drawText(stats, l + 20f, cy + (b - t) * 0.27f, mText);

            // Tab pills on the right
            float tabW = (r - l) * 0.095f;
            float gap = 8f;
            float pillsLeft = r - 16f - (tabW * 5f + gap * 4f);
            float tabTop = t + (b - t) * 0.18f;
            float tabBot = b - (b - t) * 0.18f;
            mText.setTextAlign(Paint.Align.CENTER);
            mText.setTextSize((tabBot - tabTop) * 0.34f);
            for (int i = 0; i < 5; i++) {
                float xl = pillsLeft + i * (tabW + gap);
                mTabRects[i].set(xl, tabTop, xl + tabW, tabBot);
                boolean active = (mSelectedTab == i);
                mPaint.setStyle(Paint.Style.FILL);
                mPaint.setColor(active ? BRASS : CARD_ALT);
                c.drawRoundRect(mTabRects[i], 10f, 10f, mPaint);
                mText.setFakeBoldText(active);
                mText.setColor(active ? 0xFF0A1222 : TEXT_MUTED);
                c.drawText(TAB_LABELS[i], mTabRects[i].centerX(), mTabRects[i].centerY() + mText.getTextSize() * 0.35f, mText);
            }
            mText.setTextAlign(Paint.Align.LEFT);
            mText.setFakeBoldText(false);
        }

        private String modeLabel() {
            if (!mHasSnap || (mScene != 6 && mScene != 7)) {
                return "CAPTAIN'S DECK READY";
            }
            if (mScene == 7) {
                return String.format(Locale.US, "BATTLE  |  ROUND %d  |  PHASE %d", mBattleRound, mBattlePhase);
            }
            char let = (mMapLetter >= 'a' && mMapLetter <= 'z') ? (char) mMapLetter : 'a';
            if (mMapNum >= 500) {
                return String.format(Locale.US, "SHIP BATTLE  |  a%03d%c", mMapNum, let);
            }
            return String.format(Locale.US, "%s  |  a%03d%c", mSkyMode == 1 ? "SKY / OVERWORLD" : "FIELD / DUNGEON", mMapNum, let);
        }

        private void drawCenter(Canvas c, float l, float t, float r, float b) {
            int tab = resolvedTab();
            if (tab == TAB_AUTO) {
                drawReadyPanel(c, l, t, r, b);
            } else if (tab == TAB_BATTLE) {
                drawBattlePanel(c, l, t, r, b);
            } else if (tab == TAB_SHIP) {
                drawShipPanel(c, l, t, r, b);
            } else if (tab == TAB_LOG) {
                drawLogPanel(c, l, t, r, b);
            } else {
                drawSkyFieldPanel(c, l, t, r, b);
            }
        }

        private void drawCard(Canvas c, float l, float t, float r, float b) {
            mTmpRect.set(l, t, r, b);
            mPaint.setStyle(Paint.Style.FILL);
            mPaint.setColor(CARD);
            c.drawRoundRect(mTmpRect, 14f, 14f, mPaint);
            mPaint.setStyle(Paint.Style.STROKE);
            mPaint.setStrokeWidth(1.5f);
            mPaint.setColor(BRASS_DIM);
            c.drawRoundRect(mTmpRect, 14f, 14f, mPaint);
        }

        private void drawReadyPanel(Canvas c, float l, float t, float r, float b) {
            drawCard(c, l, t, r, b);
            float cx = (l + r) * 0.5f;
            float cy = (t + b) * 0.5f;
            mText.setTextAlign(Paint.Align.CENTER);
            mText.setFakeBoldText(true);
            mText.setTextSize(36f);
            mText.setColor(BRASS);
            c.drawText("Captain's Deck Ready — AYN Thor Dual-Screen Active", cx, cy - 55f, mText);

            mText.setFakeBoldText(false);
            mText.setTextSize(24f);
            mText.setColor(TEXT_MAIN);
            c.drawText(String.format(Locale.US, "Screen-2 (1240x1080)  •  Mods Loaded: %d  •  Claims: %d", mModCount, mClaimsCount),
                    cx, cy, mText);
            mText.setTextSize(20f);
            mText.setColor(TEXT_MUTED);
            c.drawText("Context switches automatically between Sky Radar, Dungeon Map, Battle Scanner, and Ship Deck.", cx, cy + 48f, mText);
            mText.setTextAlign(Paint.Align.LEFT);
        }

        private void drawSkyFieldPanel(Canvas c, float l, float t, float r, float b) {
            float mid = l + (r - l) * 0.48f;
            float gap = 14f;
            float leftR = mid - gap * 0.5f;
            // Left card: 16x16 Dungeon Fog-of-War kmap when has_kmap == 1, else 12x14 World Visited Grid
            drawCard(c, l, t, leftR, b);
            boolean showKmap = mHasKmap;
            mText.setFakeBoldText(true);
            mText.setTextSize(21f);
            mText.setColor(BRASS);
            c.drawText(showKmap ? "DUNGEON FOG-OF-WAR (16x16)" : "WORLD VISITED GRID (12x14)", l + 20f, t + 34f, mText);

            if (showKmap) {
                int pct = (mKmapCellsExplored * 100) / 256;
                String badge = String.format(Locale.US, "%d%% EXPLORED (%d/256)", pct, mKmapCellsExplored);
                float bw = 205f;
                mTmpRect.set(leftR - bw - 14f, t + 11f, leftR - 14f, t + 41f);
                mPaint.setStyle(Paint.Style.FILL);
                mPaint.setColor(pct >= 100 ? 0xFF422006 : 0xFF0C2D48);
                c.drawRoundRect(mTmpRect, 9f, 9f, mPaint);
                mPaint.setStyle(Paint.Style.STROKE);
                mPaint.setStrokeWidth(1.5f);
                mPaint.setColor(pct >= 100 ? SP_GOLD : 0xFF38BDF8);
                c.drawRoundRect(mTmpRect, 9f, 9f, mPaint);
                mText.setTextAlign(Paint.Align.CENTER);
                mText.setTextSize(14f);
                mText.setColor(pct >= 100 ? SP_GOLD : 0xFF7DD3FC);
                c.drawText(badge, mTmpRect.centerX(), mTmpRect.centerY() + 5f, mText);
                mText.setTextAlign(Paint.Align.LEFT);
            }
            mText.setFakeBoldText(false);

            float gx = l + 24f;
            float gy = t + 52f;
            float gw = leftR - l - 48f;
            float gh = b - gy - 20f;
            int cols = showKmap ? 16 : 14;
            int rows = showKmap ? 16 : 12;
            float cw = gw / cols;
            float ch = gh / rows;
            for (int row = 0; row < rows; row++) {
                for (int col = 0; col < cols; col++) {
                    int bitIdx = row * cols + col;
                    boolean on = showKmap
                            ? ((mKmapBits[bitIdx >> 3] & (1 << (bitIdx & 7))) != 0)
                            : ((mWorldVisited[bitIdx >> 3] & (1 << (bitIdx & 7))) != 0);
                    mTmpRect.set(gx + col * cw + 2f, gy + row * ch + 2f,
                            gx + (col + 1) * cw - 2f, gy + (row + 1) * ch - 2f);
                    mPaint.setStyle(Paint.Style.FILL);
                    mPaint.setColor(on ? (showKmap ? 0xFF38BDF8 : BRASS) : CARD_ALT);
                    c.drawRoundRect(mTmpRect, 3f, 3f, mPaint);
                    if (showKmap && on) {
                        mPaint.setStyle(Paint.Style.STROKE);
                        mPaint.setStrokeWidth(1f);
                        mPaint.setColor(SP_GOLD);
                        c.drawRoundRect(mTmpRect, 3f, 3f, mPaint);
                    }
                }
            }

            // Right top: Exploration, Area Chests & Cupil
            float rl = mid + gap * 0.5f;
            float splitY = t + (b - t) * 0.45f;
            drawCard(c, rl, t, r, splitY - gap * 0.5f);
            mText.setFakeBoldText(true);
            mText.setTextSize(21f);
            mText.setColor(BRASS);
            boolean inFieldRoom = (mSkyMode == 0 && mMapNum < 500);
            c.drawText(inFieldRoom ? "ROOM TREASURE & EXPLORATION" : "EXPLORATION & CUPIL", rl + 20f, t + 34f, mText);
            mText.setFakeBoldText(false);

            if (inFieldRoom) {
                float pillL = rl + 20f;
                float pillR = r - 20f;
                float pillT = t + 48f;
                float pillB = t + 92f;
                boolean noChests = (mAreaChestsTotal == 0);
                boolean allClear = (mAreaChestsTotal > 0 && mAreaChestsOpened >= mAreaChestsTotal);
                mTmpRect.set(pillL, pillT, pillR, pillB);
                mPaint.setStyle(Paint.Style.FILL);
                mPaint.setColor(allClear ? 0xFF422006 : (noChests ? CARD_ALT : 0xFF0C2D48));
                c.drawRoundRect(mTmpRect, 10f, 10f, mPaint);
                mPaint.setStyle(Paint.Style.STROKE);
                mPaint.setStrokeWidth(2f);
                mPaint.setColor(allClear ? SP_GOLD : (noChests ? BRASS_DIM : 0xFF38BDF8));
                c.drawRoundRect(mTmpRect, 10f, 10f, mPaint);

                String chestText = noChests
                        ? "AREA CHESTS: NO CHESTS IN ROOM"
                        : (allClear
                            ? String.format(Locale.US, "AREA CHESTS: %d / %d  •  ALL CLEAR", mAreaChestsOpened, mAreaChestsTotal)
                            : String.format(Locale.US, "AREA CHESTS: %d / %d", mAreaChestsOpened, mAreaChestsTotal));
                mText.setTextAlign(Paint.Align.CENTER);
                mText.setFakeBoldText(true);
                mText.setTextSize(19f);
                mText.setColor(allClear ? SP_GOLD : (noChests ? TEXT_MUTED : 0xFF7DD3FC));
                c.drawText(chestText, mTmpRect.centerX(), mTmpRect.centerY() + 7f, mText);
                mText.setTextAlign(Paint.Align.LEFT);
                mText.setFakeBoldText(false);

                mText.setTextSize(19f);
                mText.setColor(TEXT_MAIN);
                c.drawText(String.format(Locale.US, "Total Chests: %d / %d   •   Discoveries: %d / 88",
                        mChestsOpened, mChestsTotal, mDiscoveries), rl + 20f, t + 124f, mText);
                c.drawText(String.format(Locale.US, "Cupil Form: %d   •   Chams: %d   •   Abirik: %d",
                        mCupilForm, mChams, mAbirikChams), rl + 20f, t + 156f, mText);
                mText.setColor(TEXT_MUTED);
                c.drawText(showKmap
                        ? String.format(Locale.US, "kmap Flag Base: %d   •   Cells Explored: %d / 256",
                                mKmapFlagBase, mKmapCellsExplored)
                        : String.format(Locale.US, "No kmap grid for a%03d%c", mMapNum,
                                (mMapLetter >= 'a' && mMapLetter <= 'z') ? (char) mMapLetter : 'a'),
                        rl + 20f, t + 188f, mText);
            } else {
                mText.setTextSize(21f);
                mText.setColor(TEXT_MAIN);
                c.drawText(String.format(Locale.US, "Discoveries: %d / 88", mDiscoveries), rl + 20f, t + 74f, mText);
                c.drawText(String.format(Locale.US, "Chests Opened: %d / %d", mChestsOpened, mChestsTotal), rl + 20f, t + 110f, mText);
                c.drawText(String.format(Locale.US, "Cupil Form: %d   •   Chams: %d   •   Abirik: %d", mCupilForm, mChams, mAbirikChams),
                        rl + 20f, t + 146f, mText);
                mText.setColor(TEXT_MUTED);
                c.drawText(String.format(Locale.US, "Story Vars B[2..6]: %d, %d, %d, %d, %d",
                        mStoryB[0], mStoryB[1], mStoryB[2], mStoryB[3], mStoryB[4]), rl + 20f, t + 182f, mText);
            }

            // Right bottom: Party Summary
            drawCard(c, rl, splitY + gap * 0.5f, r, b);
            drawPartyList(c, rl + 20f, splitY + gap * 0.5f + 16f, r - 20f, b - 16f);
        }

        private void drawPartyList(Canvas c, float l, float t, float r, float b) {
            mText.setFakeBoldText(true);
            mText.setTextSize(22f);
            mText.setColor(BRASS);
            c.drawText("ACTIVE PARTY", l, t + 20f, mText);
            mText.setFakeBoldText(false);

            float y = t + 38f;
            float rowH = (b - y) / 4f;
            for (int slot = 0; slot < 4; slot++) {
                int ch = mActiveParty[slot];
                if (ch >= 6) {
                    continue;
                }
                float ry = y + slot * rowH;
                mText.setTextSize(20f);
                mText.setColor(TEXT_MAIN);
                c.drawText(String.format(Locale.US, "%s  Lv%d", CHAR_NAMES[ch], mPartyLevel[ch]), l, ry + 24f, mText);

                float barL = l + 170f;
                float barW = (r - barL) * 0.54f;
                drawBar(c, barL, ry + 6f, barL + barW, ry + 26f, mPartyHp[ch], Math.max(1, mPartyHpMax[ch]), HP_GREEN,
                        String.format(Locale.US, "HP %d/%d", mPartyHp[ch], mPartyHpMax[ch]));
                float mpL = barL + barW + 12f;
                drawBar(c, mpL, ry + 6f, r, ry + 26f, mPartyMp[ch], Math.max(1, mPartyMpMax[ch]), MP_BLUE,
                        String.format(Locale.US, "MP %d/%d", mPartyMp[ch], mPartyMpMax[ch]));
            }
        }

        private void drawBattlePanel(Canvas c, float l, float t, float r, float b) {
            float topH = (b - t) * 0.16f;
            float partyH = (b - t) * 0.22f;
            float gap = 10f;

            // Top: Turn order + Spirit gauge
            drawCard(c, l, t, r, t + topH);
            float mid = l + (r - l) * 0.66f;
            mText.setFakeBoldText(true);
            mText.setTextSize(19f);
            mText.setColor(BRASS);
            c.drawText("TURN ORDER", l + 16f, t + 26f, mText);
            float tx = l + 16f;
            float ty = t + 36f;
            float tw = (mid - tx - 16f) / 12f;
            mText.setTextAlign(Paint.Align.CENTER);
            for (int i = 0; i < 12; i++) {
                int s = mTurnOrder[i];
                if (s < 0 || s >= 12) {
                    continue;
                }
                mTmpRect.set(tx + i * tw + 2f, ty, tx + (i + 1) * tw - 2f, t + topH - 12f);
                mPaint.setStyle(Paint.Style.FILL);
                mPaint.setColor(s < 4 ? 0xFF1D4ED8 : 0xFF991B1B);
                c.drawRoundRect(mTmpRect, 7f, 7f, mPaint);
                if (i == mOrderCursor) {
                    mPaint.setStyle(Paint.Style.STROKE);
                    mPaint.setStrokeWidth(3f);
                    mPaint.setColor(SP_GOLD);
                    c.drawRoundRect(mTmpRect, 7f, 7f, mPaint);
                }
                mText.setColor(TEXT_MAIN);
                mText.setTextSize(18f);
                c.drawText(s < 4 ? "P" + (s + 1) : "E" + (s - 3), mTmpRect.centerX(), mTmpRect.centerY() + 6f, mText);
            }
            mText.setTextAlign(Paint.Align.LEFT);
            mText.setFakeBoldText(false);

            // Spirit Gauge
            mText.setFakeBoldText(true);
            mText.setTextSize(19f);
            mText.setColor(SP_GOLD);
            c.drawText(String.format(Locale.US, "SPIRIT  %d / %d  (+%d free)", mSpCur, mSpMax, mSpRem), mid + 10f, t + 28f, mText);
            mText.setFakeBoldText(false);
            drawBar(c, mid + 10f, t + 40f, r - 16f, t + topH - 14f, mSpCur, Math.max(1, mSpMax), SP_GOLD, "");

            // Party quick strip with tappable Moon Stone pills
            float pt = t + topH + gap;
            float pb = pt + partyH;
            drawCard(c, l, pt, r, pb);
            float colW = (r - l - 24f) / 4f;
            for (int i = 0; i < 4; i++) {
                float cl = l + 12f + i * colW;
                float cr = cl + colW - 8f;
                int ch = mActiveParty[i];
                String nm = (ch < 6) ? CHAR_NAMES[ch] : ("Slot " + (i + 1));
                mText.setFakeBoldText(true);
                mText.setTextSize(19f);
                mText.setColor(mActPresent[i] && mActAlive[i] ? TEXT_MAIN : TEXT_MUTED);
                c.drawText(nm, cl + 6f, pt + 26f, mText);
                mText.setFakeBoldText(false);

                int stone = mActStone[i];
                mPartyStoneRects[i].set(cr - 76f, pt + 6f, cr - 4f, pt + 34f);
                mPaint.setStyle(Paint.Style.FILL);
                mPaint.setColor(stone < 6 ? STONE_COLORS[stone] : CARD_ALT);
                c.drawRoundRect(mPartyStoneRects[i], 8f, 8f, mPaint);
                mText.setTextAlign(Paint.Align.CENTER);
                mText.setTextSize(16f);
                mText.setFakeBoldText(true);
                mText.setColor(stone == 5 || stone == 4 ? 0xFF0A1222 : TEXT_MAIN);
                c.drawText(stone < 6 ? STONE_NAMES[stone] : "---", mPartyStoneRects[i].centerX(), mPartyStoneRects[i].centerY() + 6f, mText);
                mText.setTextAlign(Paint.Align.LEFT);
                mText.setFakeBoldText(false);

                drawBar(c, cl + 6f, pt + 42f, cr - 6f, pt + 66f, mActHp[i], Math.max(1, mActHpMax[i]), HP_GREEN,
                        String.format(Locale.US, "HP %d/%d", mActHp[i], mActHpMax[i]));
                drawBar(c, cl + 6f, pt + 74f, cr - 6f, pt + 96f, mActMp[i], Math.max(1, mActMpMax[i]), MP_BLUE,
                        String.format(Locale.US, "MP %d/%d", mActMp[i], mActMpMax[i]));
            }

            // Enemy & Boss Tactical Scanner (slots 4..11)
            float et = pb + gap;
            drawCard(c, l, et, r, b);
            mText.setFakeBoldText(true);
            mText.setTextSize(20f);
            mText.setColor(ENEMY_RED);
            c.drawText("ENEMY & BOSS TACTICAL SCANNER", l + 16f, et + 28f, mText);
            mText.setFakeBoldText(false);

            float rowTop = et + 38f;
            float rowH = (b - rowTop - 10f) / 4f;
            int shown = 0;
            for (int slot = 4; slot < 12 && shown < 8; slot++) {
                if (!mActPresent[slot]) {
                    continue;
                }
                int col = shown / 4;
                int row = shown % 4;
                float sl = l + 16f + col * ((r - l - 32f) * 0.5f + 6f);
                float sr = sl + (r - l - 44f) * 0.5f;
                float st = rowTop + row * rowH;
                float sb = st + rowH - 6f;
                shown++;

                mTmpRect.set(sl, st, sr, sb);
                mPaint.setStyle(Paint.Style.FILL);
                mPaint.setColor(CARD_ALT);
                c.drawRoundRect(mTmpRect, 8f, 8f, mPaint);

                mText.setTextSize(17f);
                mText.setColor(mActAlive[slot] ? TEXT_MAIN : TEXT_MUTED);
                c.drawText(String.format(Locale.US, "E%d #%d", slot - 3, mActId[slot]), sl + 10f, st + 22f, mText);

                drawBar(c, sl + 135f, st + 6f, sr - 10f, st + 26f, mActHp[slot], Math.max(1, mActHpMax[slot]), ENEMY_RED,
                        String.format(Locale.US, "%d / %d", mActHp[slot], mActHpMax[slot]));

                // 6-color Moon Stone resistance matrix
                float mx = sl + 10f;
                float mw = (sr - sl - 20f) / 6f;
                mText.setTextAlign(Paint.Align.CENTER);
                mText.setTextSize(14f);
                for (int k = 0; k < 6; k++) {
                    int mult = mActElem[slot][k];
                    mTmpRect.set(mx + k * mw + 2f, st + 32f, mx + (k + 1) * mw - 2f, sb - 5f);
                    mPaint.setStyle(Paint.Style.FILL);
                    mPaint.setColor(mult > 10 ? 0xFF14532D : (mult == 0 ? 0xFF334155 : (mult < 10 ? 0xFF7F1D1D : 0xFF1E293B)));
                    c.drawRoundRect(mTmpRect, 5f, 5f, mPaint);
                    mText.setColor(STONE_COLORS[k]);
                    String txt = mult == 0 ? "IMM" : String.format(Locale.US, "%s %.1fx", STONE_NAMES[k], mult / 10.0f);
                    c.drawText(txt, mTmpRect.centerX(), mTmpRect.centerY() + 5f, mText);
                }
                mText.setTextAlign(Paint.Align.LEFT);
            }
            if (shown == 0) {
                mText.setTextSize(22f);
                mText.setColor(TEXT_MUTED);
                c.drawText("No active enemy actors in 0x80309DE4[4..11]", l + 20f, rowTop + 40f, mText);
            }
        }

        private void drawShipPanel(Canvas c, float l, float t, float r, float b) {
            drawCard(c, l, t, r, b);
            mText.setFakeBoldText(true);
            mText.setTextSize(24f);
            mText.setColor(BRASS);
            c.drawText("SHIP BATTLE TELEMETRY", l + 24f, t + 40f, mText);
            mText.setFakeBoldText(false);

            float bw = r - l - 48f;
            mText.setTextSize(22f);
            mText.setColor(TEXT_MAIN);
            c.drawText(String.format(Locale.US, "PLAYER SHIP HULL: %,d / %,d", mShipHp, mShipMaxHp), l + 24f, t + 100f, mText);
            drawBar(c, l + 24f, t + 114f, l + 24f + bw, t + 154f, mShipHp, Math.max(1, mShipMaxHp), HP_GREEN, "");

            c.drawText(String.format(Locale.US, "ENEMY SHIP HULL: %,d / %,d", mEnemyShipHp, mEnemyShipMaxHp), l + 24f, t + 210f, mText);
            drawBar(c, l + 24f, t + 224f, l + 24f + bw, t + 264f, mEnemyShipHp, Math.max(1, mEnemyShipMaxHp), ENEMY_RED, "");

            c.drawText(String.format(Locale.US, "SHIP SPIRIT: %d / %d  (+%d / turn)", mShipSp, mShipSpMax, mShipSpRegen),
                    l + 24f, t + 320f, mText);
            drawBar(c, l + 24f, t + 334f, l + 24f + bw, t + 370f, mShipSp, Math.max(1, mShipSpMax), SP_GOLD, "");
        }

        private void drawLogPanel(Canvas c, float l, float t, float r, float b) {
            float gap = 14f;
            float mid = l + (r - l) * 0.51f;
            float leftR = mid - gap * 0.5f;
            float rightL = mid + gap * 0.5f;
            float splitY = t + (b - t) * 0.46f;

            // Left Top: Blue Rogues Crew Roster (22 badges from crew_mask)
            drawCard(c, l, t, leftR, splitY - gap * 0.5f);
            mText.setFakeBoldText(true);
            mText.setTextSize(20f);
            mText.setColor(BRASS);
            c.drawText("CREW ROSTER", l + 18f, t + 32f, mText);
            mText.setTextAlign(Paint.Align.RIGHT);
            mText.setTextSize(17f);
            mText.setColor(mCrewCount >= 22 ? SP_GOLD : TEXT_MAIN);
            c.drawText(String.format(Locale.US, "%d / 22 Recruited", mCrewCount), leftR - 18f, t + 32f, mText);
            mText.setTextAlign(Paint.Align.LEFT);
            mText.setFakeBoldText(false);

            float cgx = l + 18f;
            float cgy = t + 48f;
            float cgw = (leftR - 18f) - cgx;
            float cgh = (splitY - gap * 0.5f - 14f) - cgy;
            float ccw = cgw / 6f;
            float cch = cgh / 4f;
            mText.setTextAlign(Paint.Align.CENTER);
            mText.setTextSize(16f);
            for (int i = 0; i < 22; i++) {
                int col = i % 6;
                int row = i / 6;
                boolean on = ((mCrewMask >>> i) & 1) != 0;
                mTmpRect.set(cgx + col * ccw + 3f, cgy + row * cch + 3f,
                        cgx + (col + 1) * ccw - 3f, cgy + (row + 1) * cch - 3f);
                mPaint.setStyle(Paint.Style.FILL);
                mPaint.setColor(on ? BRASS : CARD_ALT);
                c.drawRoundRect(mTmpRect, 8f, 8f, mPaint);
                mPaint.setStyle(Paint.Style.STROKE);
                mPaint.setStrokeWidth(1.5f);
                mPaint.setColor(on ? SP_GOLD : BRASS_DIM);
                c.drawRoundRect(mTmpRect, 8f, 8f, mPaint);
                mText.setFakeBoldText(on);
                mText.setColor(on ? 0xFF0A1222 : TEXT_MUTED);
                c.drawText(String.format(Locale.US, "C%02d", i + 1), mTmpRect.centerX(), mTmpRect.centerY() + 6f, mText);
            }
            mText.setTextAlign(Paint.Align.LEFT);
            mText.setFakeBoldText(false);

            // Left Bottom: Wanted Bounty Board (8 pills from bounties[0..7])
            float botT = splitY + gap * 0.5f;
            drawCard(c, l, botT, leftR, b);
            mText.setFakeBoldText(true);
            mText.setTextSize(20f);
            mText.setColor(BRASS);
            c.drawText("WANTED BOUNTY BOARD", l + 18f, botT + 32f, mText);
            mText.setTextAlign(Paint.Align.RIGHT);
            mText.setTextSize(17f);
            mText.setColor(mBountiesClaimed >= 8 ? SP_GOLD : TEXT_MAIN);
            c.drawText(String.format(Locale.US, "%d / 8 Claimed", mBountiesClaimed), leftR - 18f, botT + 32f, mText);
            mText.setTextAlign(Paint.Align.LEFT);
            mText.setFakeBoldText(false);

            float bgx = l + 18f;
            float bgy = botT + 48f;
            float bgw = (leftR - 18f) - bgx;
            float bgh = (b - 14f) - bgy;
            float bcw = bgw / 2f;
            float bch = bgh / 4f;
            for (int i = 0; i < 8; i++) {
                int col = i % 2;
                int row = i / 2;
                int st = mBounties[i];
                float pl = bgx + col * bcw + 4f;
                float pt = bgy + row * bch + 4f;
                float pr = bgx + (col + 1) * bcw - 4f;
                float pb = bgy + (row + 1) * bch - 4f;

                int fill = CARD_ALT;
                int border = BRASS_DIM;
                int txtColor = TEXT_MUTED;
                String stLabel = "UNSEEN";
                if (st == 1) {
                    fill = 0xFF1E3A8A;
                    border = 0xFF60A5FA;
                    txtColor = 0xFFDBEAFE;
                    stLabel = "ACTIVE";
                } else if (st == 2) {
                    fill = 0xFF78350F;
                    border = SP_GOLD;
                    txtColor = SP_GOLD;
                    stLabel = "DEFEATED";
                } else if (st >= 3) {
                    fill = 0xFF14532D;
                    border = HP_GREEN;
                    txtColor = 0xFFD1FAE5;
                    stLabel = "CLAIMED";
                }
                mTmpRect.set(pl, pt, pr, pb);
                mPaint.setStyle(Paint.Style.FILL);
                mPaint.setColor(fill);
                c.drawRoundRect(mTmpRect, 9f, 9f, mPaint);
                mPaint.setStyle(Paint.Style.STROKE);
                mPaint.setStrokeWidth(1.5f);
                mPaint.setColor(border);
                c.drawRoundRect(mTmpRect, 9f, 9f, mPaint);

                mText.setFakeBoldText(true);
                mText.setTextSize(16f);
                mText.setColor(TEXT_MAIN);
                c.drawText(String.format(Locale.US, "#%d", i + 1), pl + 12f, mTmpRect.centerY() + 6f, mText);
                mText.setTextAlign(Paint.Align.RIGHT);
                mText.setColor(txtColor);
                c.drawText(stLabel, pr - 12f, mTmpRect.centerY() + 6f, mText);
                mText.setTextAlign(Paint.Align.LEFT);
                mText.setFakeBoldText(false);
            }

            // Right Card: Expansion & Mod Quests Checklist + Diagnostics Footer
            drawCard(c, rightL, t, r, b);
            mText.setFakeBoldText(true);
            mText.setTextSize(20f);
            mText.setColor(BRASS);
            c.drawText("EXPANSION & MOD QUESTS", rightL + 18f, t + 32f, mText);
            mText.setTextAlign(Paint.Align.RIGHT);
            mText.setTextSize(17f);
            mText.setColor(TEXT_MUTED);
            c.drawText(String.format(Locale.US, "%d Active Claim%s", mActiveClaimsCount, mActiveClaimsCount == 1 ? "" : "s"),
                    r - 18f, t + 32f, mText);
            mText.setTextAlign(Paint.Align.LEFT);
            mText.setFakeBoldText(false);

            float qTop = t + 48f;
            float footerTop = b - 68f;
            if (mActiveClaimsCount == 0) {
                mText.setTextAlign(Paint.Align.CENTER);
                mText.setTextSize(20f);
                mText.setColor(TEXT_MUTED);
                c.drawText("No expansion quests claimed", (rightL + r) * 0.5f, (qTop + footerTop) * 0.5f, mText);
                mText.setTextAlign(Paint.Align.LEFT);
            } else {
                float rowH = Math.min(44f, (footerTop - qTop - 8f) / Math.max(1, mActiveClaimsCount));
                for (int i = 0; i < mActiveClaimsCount; i++) {
                    float ry = qTop + i * rowH;
                    boolean done = mClaimStates[i];
                    mTmpRect.set(rightL + 18f, ry + 3f, r - 18f, ry + rowH - 4f);
                    mPaint.setStyle(Paint.Style.FILL);
                    mPaint.setColor(done ? 0xFF2D2309 : CARD_ALT);
                    c.drawRoundRect(mTmpRect, 8f, 8f, mPaint);
                    if (done) {
                        mPaint.setStyle(Paint.Style.STROKE);
                        mPaint.setStrokeWidth(1.5f);
                        mPaint.setColor(SP_GOLD);
                        c.drawRoundRect(mTmpRect, 8f, 8f, mPaint);
                    }

                    mText.setFakeBoldText(true);
                    mText.setTextSize(16f);
                    mText.setColor(done ? SP_GOLD : TEXT_MUTED);
                    c.drawText(done ? "[✓]" : "[ ]", rightL + 28f, mTmpRect.centerY() + 6f, mText);

                    mText.setFakeBoldText(done);
                    mText.setColor(done ? TEXT_MAIN : TEXT_MUTED);
                    String modId = mClaimModIds[i] != null ? mClaimModIds[i] : "";
                    String cname = mClaimNames[i] != null ? mClaimNames[i] : "";
                    c.drawText(modId + " • " + cname, rightL + 66f, mTmpRect.centerY() + 6f, mText);

                    mText.setTextAlign(Paint.Align.RIGHT);
                    mText.setTextSize(14f);
                    mText.setColor(TEXT_MUTED);
                    c.drawText(String.format(Locale.US, "F%d", mClaimFlagIds[i]), r - 28f, mTmpRect.centerY() + 5f, mText);
                    mText.setTextAlign(Paint.Align.LEFT);
                }
                mText.setFakeBoldText(false);
            }

            // Diagnostics Footer
            mPaint.setStyle(Paint.Style.STROKE);
            mPaint.setStrokeWidth(1f);
            mPaint.setColor(BRASS_DIM);
            c.drawLine(rightL + 18f, footerTop, r - 18f, footerTop, mPaint);

            mText.setTextSize(15f);
            mText.setColor(TEXT_MUTED);
            char let = (mMapLetter >= 'a' && mMapLetter <= 'z') ? (char) mMapLetter : 'a';
            c.drawText(String.format(Locale.US, "Frame %d  |  Mods %d  |  Scene %d  |  Map a%03d%c  |  Enc %s",
                    mFrameCounter, mModCount, mScene, mMapNum, let, encLabel()),
                    rightL + 18f, footerTop + 24f, mText);
            if (System.currentTimeMillis() < mToastUntilMs && !mToast.isEmpty()) {
                mText.setColor(SP_GOLD);
                c.drawText("Last Action: " + mToast, rightL + 18f, footerTop + 48f, mText);
            } else {
                c.drawText(String.format(Locale.US, "Discoveries: %d/88  |  Total Chests: %d/%d  |  Claims: %d",
                        mDiscoveries, mChestsOpened, mChestsTotal, mClaimsCount),
                        rightL + 18f, footerTop + 48f, mText);
            }
        }

        private void drawTouchDeck(Canvas c, float l, float t, float r, float b) {
            float gap = 12f;
            float btnW = (r - l - gap * 3f) / 4f;
            mText.setTextAlign(Paint.Align.CENTER);
            mText.setTextSize((b - t) * 0.25f);

            String[] labels = {
                    mTurboActive ? "TURBO: ON" : "TURBO: OFF",
                    "ENC: " + encLabel(),
                    mEventLocked ? "SAVE (LOCKED)" : "SAVE NOW",
                    mMenuOpen ? "MENU: OPEN" : "PORT MENU"
            };
            boolean[] enabled = {true, !mEventLocked, !mEventLocked, true};
            boolean[] lit = {mTurboActive, mEncounterMult == 0, false, mMenuOpen};

            for (int i = 0; i < 4; i++) {
                float bl = l + i * (btnW + gap);
                mDeckRects[i].set(bl, t, bl + btnW, b);
                mPaint.setStyle(Paint.Style.FILL);
                if (!enabled[i]) {
                    mPaint.setColor(0xFF0E1628);
                } else if (lit[i]) {
                    mPaint.setColor(BRASS);
                } else {
                    mPaint.setColor(CARD_ALT);
                }
                c.drawRoundRect(mDeckRects[i], 14f, 14f, mPaint);
                mPaint.setStyle(Paint.Style.STROKE);
                mPaint.setStrokeWidth(2f);
                mPaint.setColor(enabled[i] ? BRASS : BRASS_DIM);
                c.drawRoundRect(mDeckRects[i], 14f, 14f, mPaint);

                mText.setFakeBoldText(true);
                mText.setColor(!enabled[i] ? 0xFF475569 : (lit[i] ? 0xFF0A1222 : TEXT_MAIN));
                c.drawText(labels[i], mDeckRects[i].centerX(), mDeckRects[i].centerY() + mText.getTextSize() * 0.35f, mText);
            }
            mText.setTextAlign(Paint.Align.LEFT);
            mText.setFakeBoldText(false);
        }

        private void drawBar(Canvas c, float l, float t, float r, float b, int val, int max, int color, String label) {
            mTmpRect.set(l, t, r, b);
            mPaint.setStyle(Paint.Style.FILL);
            mPaint.setColor(0xFF0A101E);
            c.drawRoundRect(mTmpRect, 6f, 6f, mPaint);
            float frac = Math.max(0f, Math.min(1f, (float) val / (float) Math.max(1, max)));
            if (frac > 0f) {
                mTmpRect.set(l, t, l + (r - l) * frac, b);
                mPaint.setColor(color);
                c.drawRoundRect(mTmpRect, 6f, 6f, mPaint);
            }
            if (label != null && !label.isEmpty()) {
                mText.setTextAlign(Paint.Align.CENTER);
                mText.setTextSize((b - t) * 0.72f);
                mText.setColor(TEXT_MAIN);
                c.drawText(label, (l + r) * 0.5f, (t + b) * 0.5f + mText.getTextSize() * 0.35f, mText);
                mText.setTextAlign(Paint.Align.LEFT);
            }
        }

        private String encLabel() {
            if (mEncounterMult == 0) {
                return "OFF";
            }
            if (mEncounterMult == 25) {
                return "0.5x";
            }
            if (mEncounterMult == 100) {
                return "2x";
            }
            return "1x";
        }

        @Override
        public boolean onTouchEvent(MotionEvent event) {
            if (event.getActionMasked() != MotionEvent.ACTION_UP) {
                return event.getActionMasked() == MotionEvent.ACTION_DOWN;
            }
            float x = event.getX();
            float y = event.getY();

            for (int i = 0; i < mTabRects.length; i++) {
                if (mTabRects[i].contains(x, y)) {
                    mSelectedTab = i;
                    invalidate();
                    return true;
                }
            }
            if (resolvedTab() == TAB_BATTLE && !mEventLocked) {
                for (int i = 0; i < mPartyStoneRects.length; i++) {
                    if (mPartyStoneRects[i].contains(x, y) && mActPresent[i]) {
                        int nextStone = (mActStone[i] + 1) % 6;
                        SoaActivity.nativeCompanionCommand(CMD_SWAP_STONE, (i << 8) | nextStone);
                        toast("Swap P" + (i + 1) + " stone -> " + STONE_NAMES[nextStone]);
                        return true;
                    }
                }
            }
            for (int i = 0; i < mDeckRects.length; i++) {
                if (mDeckRects[i].contains(x, y)) {
                    if (i == 0) {
                        SoaActivity.nativeCompanionCommand(CMD_TURBO_TOGGLE, 0);
                        toast("Turbo toggled");
                    } else if (i == 1 && !mEventLocked) {
                        SoaActivity.nativeCompanionCommand(CMD_CYCLE_ENCOUNTERS, 0);
                        toast("Encounter rate cycled");
                    } else if (i == 2 && !mEventLocked) {
                        SoaActivity.nativeCompanionCommand(CMD_SAVENOW, 0);
                        toast("Save Now requested");
                    } else if (i == 3) {
                        SoaActivity.nativeCompanionCommand(CMD_MENU_TOGGLE, 0);
                        toast("Port Menu toggled");
                    }
                    invalidate();
                    return true;
                }
            }
            return true;
        }

        private void toast(String msg) {
            mToast = msg;
            mToastUntilMs = System.currentTimeMillis() + 3000L;
        }
    }
}
