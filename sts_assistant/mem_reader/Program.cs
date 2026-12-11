using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Diagnostics.Runtime;

namespace Sts2MemReader;

internal static class ClrExt
{
    public static ClrObject ReadObj(this ClrObject obj, string field)
    {
        if (!obj.IsValid || obj.IsNull || obj.Type is null) return default;
        var f = obj.Type.GetFieldByName(field);
        if (f is null) return default;
        try { return obj.ReadObjectField(field); } catch { return default; }
    }

    public static int ReadInt(this ClrObject obj, string field, int def = 0)
    {
        if (!obj.IsValid || obj.IsNull || obj.Type is null) return def;
        var f = obj.Type.GetFieldByName(field);
        if (f is null) return def;
        try { return obj.ReadField<int>(field); } catch { return def; }
    }

    public static bool ReadBool(this ClrObject obj, string field, bool def = false)
    {
        if (!obj.IsValid || obj.IsNull || obj.Type is null) return def;
        var f = obj.Type.GetFieldByName(field);
        if (f is null) return def;
        try { return obj.ReadField<bool>(field); } catch { return def; }
    }

    public static string ReadStr(this ClrObject obj, string field, string def = "")
    {
        if (!obj.IsValid || obj.IsNull || obj.Type is null) return def;
        var f = obj.Type.GetFieldByName(field);
        if (f is null) return def;
        try { return obj.ReadStringField(field) ?? def; } catch { return def; }
    }

    public static IEnumerable<ClrObject> EnumerateList(this ClrObject listObj)
    {
        if (!listObj.IsValid || listObj.IsNull || listObj.Type is null) yield break;
        var items = listObj.ReadObj("_items");
        int size = listObj.ReadInt("_size", -1);
        if (!items.IsValid || items.IsNull || !items.IsArray || size <= 0) yield break;
        var arr = items.AsArray();
        int limit = Math.Min(size, arr.Length);
        for (int i = 0; i < limit; i++)
        {
            var elem = arr.GetObjectValue(i);
            if (elem.IsValid && !elem.IsNull) yield return elem;
        }
    }

    public static HashSet<int> ReadIntHashSet(this ClrObject setObj)
    {
        var res = new HashSet<int>();
        if (!setObj.IsValid || setObj.IsNull) return res;
        var entries = setObj.ReadObj("_entries");
        int count = setObj.ReadInt("_count", 0);
        if (!entries.IsValid || entries.IsNull || !entries.IsArray || count <= 0) return res;
        var arr = entries.AsArray();
        int limit = arr.Length;
        for (int i = 0; i < limit; i++)
        {
            try
            {
                var sv = arr.GetStructValue(i);
                int hc = sv.ReadField<int>("HashCode");
                if (hc < 0) continue; // free slot in .NET HashSet<T>
                int val = sv.ReadField<int>("Value");
                if (val > 0) res.Add(val);
            }
            catch { }
        }
        return res;
    }

    public static IEnumerable<ClrObject> EnumerateObjHashSet(this ClrObject setObj)
    {
        if (!setObj.IsValid || setObj.IsNull) yield break;
        var entries = setObj.ReadObj("_entries");
        int count = setObj.ReadInt("_count", 0);
        if (!entries.IsValid || entries.IsNull || !entries.IsArray || count <= 0) yield break;
        var arr = entries.AsArray();
        int limit = arr.Length;
        for (int i = 0; i < limit; i++)
        {
            ClrObject val = default;
            try
            {
                var sv = arr.GetStructValue(i);
                int hc = sv.ReadField<int>("HashCode");
                if (hc < 0) continue;
                val = sv.ReadObjectField("Value");
            }
            catch { continue; }
            if (val.IsValid && !val.IsNull) yield return val;
        }
    }

    public static string ReadModelId(this ClrObject idObj)
    {
        if (!idObj.IsValid || idObj.IsNull) return "";
        string cat = idObj.ReadStr("<Category>k__BackingField");
        string entry = idObj.ReadStr("<Entry>k__BackingField");
        if (!string.IsNullOrEmpty(entry))
            return string.IsNullOrEmpty(cat) ? entry : $"{cat}.{entry}";
        return "";
    }

    public static string ReadModelEntry(this ClrObject modelObj)
    {
        if (!modelObj.IsValid || modelObj.IsNull) return "";
        return modelObj.ReadObj("<Id>k__BackingField").ReadModelId();
    }

    public static Dictionary<string, string> ReadDynamicStringVars(this ClrObject modelObj)
    {
        var result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var dvSet = modelObj.ReadObj("_dynamicVars");
        if (!dvSet.IsValid || dvSet.IsNull) return result;
        var dict = dvSet.ReadObj("_vars");
        if (!dict.IsValid || dict.IsNull) return result;
        var entries = dict.ReadObj("_entries");
        int count = dict.ReadInt("_count", 0);
        if (!entries.IsValid || entries.IsNull || !entries.IsArray || count <= 0) return result;

        var arr = entries.AsArray();
        int limit = arr.Length;
        for (int i = 0; i < limit; i++)
        {
            try
            {
                var entryVal = arr.GetStructValue(i);
                var valObj = entryVal.ReadObjectField("value");
                if (!valObj.IsValid || valObj.IsNull) continue;
                string vName = valObj.ReadStr("<Name>k__BackingField");
                if (string.IsNullOrEmpty(vName)) continue;
                if (valObj.Type?.GetFieldByName("<StringValue>k__BackingField") is not null)
                {
                    string sv = valObj.ReadStr("<StringValue>k__BackingField");
                    if (!string.IsNullOrEmpty(sv)) result[vName] = sv;
                }
            }
            catch { }
        }
        return result;
    }

    public static Dictionary<string, double> ReadDynamicVars(this ClrObject modelObj)
    {
        var result = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        var dvSet = modelObj.ReadObj("_dynamicVars");
        if (!dvSet.IsValid || dvSet.IsNull) return result;
        var dict = dvSet.ReadObj("_vars");
        if (!dict.IsValid || dict.IsNull) return result;
        var entries = dict.ReadObj("_entries");
        int count = dict.ReadInt("_count", 0);
        if (!entries.IsValid || entries.IsNull || !entries.IsArray || count <= 0) return result;

        var arr = entries.AsArray();
        int limit = arr.Length;
        for (int i = 0; i < limit; i++)
        {
            try
            {
                var entryVal = arr.GetStructValue(i);
                var valObj = entryVal.ReadObjectField("value");
                if (!valObj.IsValid || valObj.IsNull) continue;
                string vName = valObj.ReadStr("<Name>k__BackingField");
                if (string.IsNullOrEmpty(vName)) continue;
                var f = valObj.Type?.GetFieldByName("_baseValue");
                if (f is not null)
                {
                    var dec = valObj.ReadField<decimal>("_baseValue");
                    result[vName] = (double)dec;
                }
            }
            catch { }
        }
        return result;
    }

    public static Dictionary<string, string> ReadStringDict(this ClrObject dictObj)
    {
        var res = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        if (!dictObj.IsValid || dictObj.IsNull) return res;
        var entries = dictObj.ReadObj("_entries");
        int count = dictObj.ReadInt("_count", 0);
        if (!entries.IsValid || entries.IsNull || !entries.IsArray || count <= 0) return res;
        var arr = entries.AsArray();
        int limit = Math.Min(count + 16, arr.Length);
        for (int i = 0; i < limit; i++)
        {
            try
            {
                var sv = arr.GetStructValue(i);
                var kObj = sv.ReadObjectField("key");
                if (!kObj.IsValid || kObj.IsNull) continue;
                string? k = kObj.AsString();
                if (string.IsNullOrEmpty(k)) continue;
                var vObj = sv.ReadObjectField("value");
                if (!vObj.IsValid || vObj.IsNull) continue;
                string? v = vObj.AsString();
                if (v is not null) res[k] = v;
            }
            catch { }
        }
        return res;
    }
}

internal sealed class LocCache
{
    private readonly Dictionary<string, Dictionary<string, string>> _tables = new(StringComparer.OrdinalIgnoreCase);
    private static readonly Regex BbCodeRegex = new(@"\[/?[a-zA-Z0-9_=#]+\]", RegexOptions.Compiled);
    private static readonly Regex CondVarRegex = new(@"\{([A-Za-z0-9_]+)(?:\.StringValue)?:cond:((?:[^{}]|\{\})*)\|([^{}]*)\}", RegexOptions.Compiled);
    private static readonly Regex PluralVarRegex = new(@"\{([A-Za-z0-9_]+):plural:((?:[^{}]|\{\})*)\}", RegexOptions.Compiled);
    private static readonly Regex VarRegex = new(@"\{([A-Za-z0-9_]+)(?:\.StringValue)?(?::[^}]*)?\}", RegexOptions.Compiled);

    public bool IsLoaded => _tables.Count > 0;

    public void LoadFromHeap(ClrHeap heap)
    {
        _tables.Clear();
        var needed = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "cards", "relics", "potions", "monsters", "events", "ancients", "encounters", "enchantments"
        };

        foreach (var obj in heap.EnumerateObjects())
        {
            if (!obj.IsValid || obj.IsFree) continue;
            if (obj.Type?.Name != "MegaCrit.Sts2.Core.Localization.LocManager") continue;
            var dictObj = obj.ReadObj("_tables");
            if (!dictObj.IsValid || dictObj.IsNull) continue;
            var entries = dictObj.ReadObj("_entries");
            int count = dictObj.ReadInt("_count", 0);
            if (!entries.IsValid || entries.IsNull || !entries.IsArray || count <= 0) continue;
            var arr = entries.AsArray();
            for (int i = 0; i < Math.Min(count + 8, arr.Length); i++)
            {
                try
                {
                    var sv = arr.GetStructValue(i);
                    var kObj = sv.ReadObjectField("key");
                    if (!kObj.IsValid || kObj.IsNull) continue;
                    string? tName = kObj.AsString();
                    if (string.IsNullOrEmpty(tName) || !needed.Contains(tName)) continue;
                    var tableObj = sv.ReadObjectField("value");
                    if (!tableObj.IsValid || tableObj.IsNull) continue;
                    var trans = tableObj.ReadObj("_translations").ReadStringDict();
                    if (trans.Count > 0) _tables[tName] = trans;
                }
                catch { }
            }
            if (_tables.Count > 0) break;
        }
    }

    public string Lookup(string table, string key)
    {
        if (string.IsNullOrEmpty(table) || string.IsNullOrEmpty(key)) return "";
        if (_tables.TryGetValue(table, out var dict) && dict.TryGetValue(key, out var val))
            return val;
        return "";
    }

    public string LookupTitle(string table, string modelId)
    {
        if (string.IsNullOrEmpty(modelId)) return "";
        string entry = modelId.Contains('.') ? modelId[(modelId.IndexOf('.') + 1)..] : modelId;
        string raw = Lookup(table, $"{entry}.title");
        return string.IsNullOrEmpty(raw) ? "" : CleanText(raw);
    }

    public string FormatLocString(ClrObject locObj, Dictionary<string, double>? extraVars = null, Dictionary<string, string>? extraStrVars = null)
    {
        if (!locObj.IsValid || locObj.IsNull) return "";
        string table = locObj.ReadStr("<locTable>P");
        string key = locObj.ReadStr("<locEntryKey>P");
        string template = Lookup(table, key);
        if (string.IsNullOrEmpty(template)) return "";

        var vars = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        if (extraVars is not null)
        {
            foreach (var kv in extraVars)
                vars[kv.Key] = ((int)Math.Round(kv.Value)).ToString();
        }
        if (extraStrVars is not null)
        {
            foreach (var kv in extraStrVars)
                if (!string.IsNullOrEmpty(kv.Value)) vars[kv.Key] = kv.Value;
        }

        // Also inspect LocString._variables dictionary
        var vDict = locObj.ReadObj("_variables");
        if (vDict.IsValid && !vDict.IsNull)
        {
            var entries = vDict.ReadObj("_entries");
            int cnt = vDict.ReadInt("_count", 0);
            if (entries.IsValid && !entries.IsNull && entries.IsArray && cnt > 0)
            {
                var arr = entries.AsArray();
                for (int i = 0; i < Math.Min(cnt + 8, arr.Length); i++)
                {
                    try
                    {
                        var sv = arr.GetStructValue(i);
                        var kObj = sv.ReadObjectField("key");
                        if (!kObj.IsValid || kObj.IsNull) continue;
                        string? k = kObj.AsString();
                        if (string.IsNullOrEmpty(k)) continue;
                        var vObj = sv.ReadObjectField("value");
                        if (!vObj.IsValid || vObj.IsNull) continue;
                        string? vt = vObj.Type?.Name;
                        if (vt == "System.String")
                            vars[k] = vObj.AsString() ?? "";
                        else if (vt == "System.Int32")
                            vars[k] = vObj.ReadField<int>("m_value").ToString();
                        else if (vObj.Type?.GetFieldByName("<StringValue>k__BackingField") is not null)
                            vars[k] = vObj.ReadStr("<StringValue>k__BackingField");
                        else if (vt == "System.Decimal")
                            vars[k] = ((int)Math.Round(vObj.ReadField<decimal>("_flags"))).ToString();
                        else if (vObj.Type?.GetFieldByName("_baseValue") is not null)
                            vars[k] = ((int)Math.Round(vObj.ReadField<decimal>("_baseValue"))).ToString();
                    }
                    catch { }
                }
            }
        }

        string replaced = CondVarRegex.Replace(template, m =>
        {
            string name = m.Groups[1].Value;
            string trueBranch = m.Groups[2].Value;
            string falseBranch = m.Groups[3].Value;
            if (vars.TryGetValue(name, out var v) && !string.IsNullOrEmpty(v))
                return trueBranch.Replace("{}", v);
            return falseBranch;
        });
        replaced = PluralVarRegex.Replace(replaced, m =>
        {
            string name = m.Groups[1].Value;
            string[] parts = m.Groups[2].Value.Split('|');
            int n = 1;
            if (vars.TryGetValue(name, out var v) && int.TryParse(v, out int parsed)) n = parsed;
            string chosen = (n == 1 || parts.Length == 1) ? parts[0] : parts[1];
            return chosen.Replace("{}", n.ToString());
        });
        replaced = VarRegex.Replace(replaced, m =>
        {
            string name = m.Groups[1].Value;
            return vars.TryGetValue(name, out var v) ? v : m.Value;
        });
        return CleanText(replaced);
    }

    public static string CleanText(string s)
    {
        return BbCodeRegex.Replace(s, "").Replace("\r", " ").Replace("\n", " ").Trim();
    }
}

internal static class Program
{
    private static Dictionary<string, object?> ParseCard(ClrObject card, LocCache loc)
    {
        string id = card.ReadModelEntry();
        string zhName = loc.LookupTitle("cards", id);
        int upg = card.ReadInt("_currentUpgradeLevel", 0);
        int starCost = Math.Max(0, card.ReadInt("_baseStarCost", 0));

        int energyCost = card.ReadInt("<CanonicalEnergyCost>k__BackingField", 1);
        bool costsX = false;
        var ecObj = card.ReadObj("_energyCost");
        if (ecObj.IsValid && !ecObj.IsNull)
        {
            int baseCost = ecObj.ReadInt("_base", energyCost);
            if (ecObj.ReadBool("<CostsX>k__BackingField"))
            {
                costsX = true;
                energyCost = 0;
            }
            else if (baseCost < 0)
            {
                energyCost = baseCost;
            }
            else
            {
                int effCost = baseCost;
                foreach (var mod in ecObj.ReadObj("_localModifiers").EnumerateList())
                {
                    int amt = mod.ReadInt("<Amount>k__BackingField", 0);
                    int mtype = mod.ReadInt("<Type>k__BackingField", 0); // 1=Absolute, 2=Relative
                    bool reduceOnly = mod.ReadBool("<IsReduceOnly>k__BackingField", false);
                    if (mtype == 1)
                        effCost = reduceOnly ? Math.Min(effCost, amt) : amt;
                    else if (mtype == 2)
                        effCost = reduceOnly ? Math.Min(effCost, effCost + amt) : (effCost + amt);
                }
                energyCost = Math.Max(0, effCost);
            }
        }

        // Also apply temporary star cost overrides if present
        foreach (var tsc in card.ReadObj("_temporaryStarCosts").EnumerateList())
        {
            int c = tsc.ReadInt("<Cost>k__BackingField", -1);
            if (c >= 0) starCost = c;
        }

        string ctype = "ATTACK";
        if (card.Type?.GetFieldByName("<Type>k__BackingField") is not null)
        {
            try
            {
                int ct = card.ReadField<int>("<Type>k__BackingField");
                ctype = ct switch { 1 => "ATTACK", 2 => "SKILL", 3 => "POWER", 4 => "STATUS", 5 => "CURSE", _ => "ATTACK" };
            }
            catch { }
        }

        int targetType = card.ReadInt("<TargetType>k__BackingField", 0); // 1=Self, 2=AnyEnemy, 3=AllEnemies, 4=RandomEnemy
        bool isAoe = targetType == 3;
        bool hasTarget = targetType == 2;
        int replayCount = Math.Max(0, card.ReadInt("_baseReplayCount", 0) + card.ReadInt("_extraReplayThisTurn", 0));

        string ench = "";
        string enchId = "";
        int enchAmount = 0;
        var enchObj = card.ReadObj("<Enchantment>k__BackingField");
        if (enchObj.IsValid && !enchObj.IsNull)
        {
            enchId = enchObj.ReadModelEntry();
            string enchZh = loc.LookupTitle("enchantments", enchId);
            ench = !string.IsNullOrEmpty(enchZh) ? enchZh : enchId;
            enchAmount = enchObj.ReadInt("_amount", 0);
            int extraDmg = enchObj.ReadInt("_extraDamage", 0);
            if (extraDmg > 0) enchAmount = Math.Max(enchAmount, extraDmg);
        }

        string affId = "";
        var affObj = card.ReadObj("<Affliction>k__BackingField");
        if (affObj.IsValid && !affObj.IsNull)
            affId = affObj.ReadModelEntry();

        // CardKeyword enum: Exhaust=1, Ethereal=2, Innate=3, Unplayable=4, Retain=5, Sly=6, Eternal=7
        var kwSet = card.ReadObj("_keywords").ReadIntHashSet();
        foreach (int k in card.ReadObj("_keywordsAddedFromOutside").ReadIntHashSet()) kwSet.Add(k);
        foreach (int k in card.ReadObj("_keywordsRemovedFromOutside").ReadIntHashSet()) kwSet.Remove(k);
        int kwBits = 0;
        foreach (int k in kwSet)
        {
            if (k >= 1 && k <= 7) kwBits |= (1 << (k - 1));
        }

        var vars = card.ReadDynamicVars();
        return new Dictionary<string, object?>
        {
            ["id"] = id,
            ["name"] = zhName,
            ["type"] = ctype,
            ["cost"] = energyCost,
            ["costs_x"] = costsX,
            ["star_cost"] = starCost,
            ["upgrades"] = upg,
            ["enchantment"] = ench,
            ["enchantment_id"] = enchId,
            ["enchantment_amount"] = enchAmount,
            ["affliction_id"] = affId,
            ["target_type"] = targetType,
            ["aoe"] = isAoe,
            ["has_target"] = hasTarget,
            ["replay_count"] = replayCount,
            ["keyword_bits"] = kwBits,
            ["exhausts"] = card.ReadBool("_exhaustOnNextPlay") || kwSet.Contains(1),
            ["ethereal"] = kwSet.Contains(2),
            ["is_playable"] = !kwSet.Contains(4),
            ["eternal"] = kwSet.Contains(7),
            ["vars"] = vars
        };
    }

    private static bool IsActiveCompletionSource(ClrObject obj)
    {
        if (!obj.IsValid || obj.IsNull) return false;
        var cs = obj.ReadObj("_completionSource");
        if (!cs.IsValid || cs.IsNull) return false;
        var task = cs.ReadObj("_task");
        if (task.IsValid && !task.IsNull)
        {
            // System.Threading.Tasks.Task.m_stateFlags: Completed = 0x1600000 (RanToCompletion | Faulted | Canceled)
            int flags = task.ReadInt("m_stateFlags", 0);
            if ((flags & 0x01600000) != 0) return false;
        }
        return true;
    }

    private static Dictionary<string, object?> CaptureSnapshot(ClrHeap heap, LocCache loc)
    {
        if (!loc.IsLoaded) loc.LoadFromHeap(heap);

        ClrObject runManager = default;
        ClrObject fallbackRunState = default;
        ClrObject combatTracker = default;
        ClrObject combatManager = default;
        var topBars = new List<ClrObject>();
        ClrObject mapScreen = default;
        ClrObject merchantScreen = default;
        ClrObject cardRewardScreen = default;
        ClrObject rewardsScreen = default;
        ClrObject deckSelectScreen = default;
        string deckSelectMode = "";
        ClrObject eventRoomNode = default;
        ClrObject restRoomNode = default;

        foreach (var obj in heap.EnumerateObjects())
        {
            if (!obj.IsValid || obj.IsFree) continue;
            string? name = obj.Type?.Name;
            if (name is null || !name.StartsWith("MegaCrit.Sts2", StringComparison.Ordinal)) continue;

            switch (name)
            {
                case "MegaCrit.Sts2.Core.Runs.RunManager":
                    runManager = obj;
                    break;
                case "MegaCrit.Sts2.Core.Runs.RunState":
                    fallbackRunState = obj;
                    break;
                case "MegaCrit.Sts2.Core.Combat.CombatStateTracker":
                    combatTracker = obj;
                    break;
                case "MegaCrit.Sts2.Core.Combat.CombatManager":
                    combatManager = obj;
                    break;
                case "MegaCrit.Sts2.Core.Nodes.CommonUi.NTopBar":
                    if (!obj.ReadBool("_disposed")) topBars.Add(obj);
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.Map.NMapScreen":
                    if (!obj.ReadBool("_disposed")) mapScreen = obj;
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.Shops.NMerchantInventory":
                    if (!obj.ReadBool("_disposed") && obj.ReadBool("<IsOpen>k__BackingField"))
                        merchantScreen = obj;
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NCardRewardSelectionScreen":
                    if (!obj.ReadBool("_disposed") && IsActiveCompletionSource(obj))
                        cardRewardScreen = obj;
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.NRewardsScreen":
                    if (!obj.ReadBool("_disposed") && !obj.ReadBool("<IsComplete>k__BackingField"))
                        rewardsScreen = obj;
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NDeckEnchantSelectScreen":
                    if (!obj.ReadBool("_disposed") && IsActiveCompletionSource(obj))
                    {
                        deckSelectScreen = obj;
                        deckSelectMode = "ENCHANT";
                    }
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NDeckUpgradeSelectScreen":
                    if (!obj.ReadBool("_disposed") && IsActiveCompletionSource(obj))
                    {
                        deckSelectScreen = obj;
                        deckSelectMode = "UPGRADE";
                    }
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NDeckTransformSelectScreen":
                    if (!obj.ReadBool("_disposed") && IsActiveCompletionSource(obj))
                    {
                        deckSelectScreen = obj;
                        deckSelectMode = "TRANSFORM";
                    }
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NDeckCardSelectScreen":
                    if (!obj.ReadBool("_disposed") && IsActiveCompletionSource(obj))
                    {
                        deckSelectScreen = obj;
                        deckSelectMode = "CARD_SELECT";
                    }
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NSimpleCardSelectScreen":
                    if (!obj.ReadBool("_disposed") && IsActiveCompletionSource(obj))
                    {
                        deckSelectScreen = obj;
                        deckSelectMode = "SIMPLE_SELECT";
                    }
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NChooseACardSelectionScreen":
                    if (!obj.ReadBool("_disposed") && IsActiveCompletionSource(obj))
                    {
                        deckSelectScreen = obj;
                        deckSelectMode = "CHOOSE_CARD";
                    }
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Rooms.NEventRoom":
                    if (!obj.ReadBool("_disposed")) eventRoomNode = obj;
                    break;
                case "MegaCrit.Sts2.Core.Nodes.Rooms.NRestSiteRoom":
                    if (!obj.ReadBool("_disposed") && !obj.ReadBool("_roomExiting")) restRoomNode = obj;
                    break;
            }
        }

        // CRITICAL: Always follow RunManager.<State>k__BackingField so stale uncollected RunStates are ignored!
        ClrObject runState = runManager.IsValid ? runManager.ReadObj("<State>k__BackingField") : default;
        if (!runState.IsValid || runState.IsNull || runState.Type?.Name != "MegaCrit.Sts2.Core.Runs.RunState")
            runState = fallbackRunState;

        if (!runState.IsValid || runState.IsNull || (runManager.IsValid && runManager.ReadBool("<HasRunEnded>k__BackingField")))
        {
            return new Dictionary<string, object?> { ["in_game"] = false };
        }

        var playersList = runState.ReadObj("_players").EnumerateList().ToList();
        if (playersList.Count == 0)
            return new Dictionary<string, object?> { ["in_game"] = false };

        // In Co-op multiplayer, always select the LOCAL player (never a teammate!).
        // Priority 1: NTopBar._player (the exact local player bound to the HUD top bar).
        // Priority 2: LocalContext.<NetId>k__BackingField matched against Player.<NetId>k__BackingField.
        ClrObject player = playersList[0];
        if (playersList.Count > 1)
        {
            bool matchedLocal = false;
            foreach (var tb in topBars)
            {
                ClrObject localFromTopBar = tb.ReadObj("_player");
                if (localFromTopBar.IsValid && !localFromTopBar.IsNull)
                {
                    var matched = playersList.FirstOrDefault(p => p.Address == localFromTopBar.Address);
                    if (matched.IsValid && !matched.IsNull)
                    {
                        player = matched;
                        matchedLocal = true;
                        break;
                    }
                }
            }
            if (!matchedLocal)
            {
                try
                {
                    var lcType = heap.Runtime.EnumerateModules()
                        .Select(m => m.GetTypeByName("MegaCrit.Sts2.Core.Context.LocalContext"))
                        .FirstOrDefault(t => t is not null);
                    var netIdField = lcType?.GetStaticFieldByName("<NetId>k__BackingField");
                    if (netIdField is not null)
                    {
                        var appDomain = heap.Runtime.AppDomains[0];
                        var nullableVal = netIdField.ReadStruct(appDomain);
                        if (nullableVal.ReadField<bool>("hasValue"))
                        {
                            ulong localNetId = nullableVal.ReadField<ulong>("value");
                            var matched = playersList.FirstOrDefault(p =>
                            {
                                try { return p.ReadField<ulong>("<NetId>k__BackingField") == localNetId; }
                                catch { return false; }
                            });
                            if (matched.IsValid && !matched.IsNull)
                                player = matched;
                        }
                    }
                }
                catch { }
            }
        }
        var creature = player.ReadObj("<Creature>k__BackingField");
        string charId = player.ReadObj("<Character>k__BackingField").ReadModelEntry();
        int curHp = creature.ReadInt("_currentHp", 80);
        int maxHp = creature.ReadInt("_maxHp", 80);
        int gold = player.ReadInt("_gold", 99);
        int maxEnergy = player.ReadInt("<MaxEnergy>k__BackingField", 3);
        int actIdx = runState.ReadInt("_currentActIndex", 0);
        int actFloor = runState.ReadInt("<ActFloor>k__BackingField", 1);
        int asc = runState.ReadInt("<AscensionLevel>k__BackingField", 0);

        var deck = player.ReadObj("<Deck>k__BackingField").ReadObj("_cards").EnumerateList().Select(c => ParseCard(c, loc)).ToList();
        var relics = player.ReadObj("_relics").EnumerateList().Select(r =>
        {
            string rid = r.ReadModelEntry();
            int cnt = -1;
            foreach (var cf in new[] { "_attacksPlayed", "_turnsSeen", "_timesLifted", "_counter", "_count" })
            {
                if (r.Type?.GetFieldByName(cf) is not null)
                {
                    cnt = r.ReadInt(cf, -1);
                    break;
                }
            }
            if (cnt < 0) cnt = r.ReadInt("<StackCount>k__BackingField", -1);
            return new Dictionary<string, object?>
            {
                ["id"] = rid,
                ["name"] = loc.LookupTitle("relics", rid),
                ["counter"] = cnt,
                ["status"] = r.ReadInt("_status", 0),
                ["is_used"] = r.ReadBool("_isUsed", false),
                ["is_wax"] = r.ReadBool("_isWax", false),
                ["is_melted"] = r.ReadBool("_isMelted", false),
                ["vars"] = r.ReadDynamicVars()
            };
        }).ToList();

        var potionSlotsRaw = player.ReadObj("_potionSlots");
        int maxPotionSlots = Math.Max(2, potionSlotsRaw.ReadInt("_size", 0));
        var potions = new List<Dictionary<string, object?>>();
        {
            var pItems = potionSlotsRaw.ReadObj("_items");
            int pSize = potionSlotsRaw.ReadInt("_size", 0);
            if (pItems.IsValid && !pItems.IsNull && pItems.IsArray && pSize > 0)
            {
                var pArr = pItems.AsArray();
                int pLim = Math.Min(pSize, pArr.Length);
                maxPotionSlots = Math.Max(2, pLim);
                for (int slotIdx = 0; slotIdx < pLim; slotIdx++)
                {
                    var pt = pArr.GetObjectValue(slotIdx);
                    if (!pt.IsValid || pt.IsNull) continue;
                    string pid = pt.ReadModelEntry();
                    if (string.IsNullOrEmpty(pid)) continue;
                    potions.Add(new Dictionary<string, object?>
                    {
                        ["id"] = pid,
                        ["name"] = loc.LookupTitle("potions", pid),
                        ["slot"] = slotIdx,
                        ["can_use"] = !pid.Contains("FAIRY", StringComparison.OrdinalIgnoreCase),
                        ["vars"] = pt.ReadDynamicVars()
                    });
                }
            }
        }

        // Act / Boss / Ancient / Run history metadata (essential for SpireNet global vector!)
        string actId = "";
        string bossEncounter = "";
        string secondBossEncounter = "";
        string ancientEvent = "";
        int normalVisited = 0, eliteVisited = 0, bossVisited = 0;
        int gameModeInt = runState.ReadInt("<GameMode>k__BackingField", 0);
        try
        {
            var actsList = runState.ReadObj("<Acts>k__BackingField").EnumerateList().ToList();
            if (actIdx >= 0 && actIdx < actsList.Count)
            {
                var actObj = actsList[actIdx];
                actId = actObj.ReadModelEntry();
                var roomsObj = actObj.ReadObj("_rooms");
                if (roomsObj.IsValid && !roomsObj.IsNull)
                {
                    bossEncounter = roomsObj.ReadObj("_boss").ReadModelEntry();
                    secondBossEncounter = roomsObj.ReadObj("<SecondBoss>k__BackingField").ReadModelEntry();
                    ancientEvent = roomsObj.ReadObj("_ancient").ReadModelEntry();
                    normalVisited = roomsObj.ReadInt("normalEncountersVisited", 0);
                    eliteVisited = roomsObj.ReadInt("eliteEncountersVisited", 0);
                    bossVisited = roomsObj.ReadInt("bossEncountersVisited", 0);
                }
            }
        }
        catch { }

        string screenType = "NONE";
        object? screenState = null;
        object? combatData = null;

        var rooms = runState.ReadObj("_currentRooms").EnumerateList().ToList();
        var curRoom = rooms.Count > 0 ? rooms[^1] : default;
        string roomTypeName = curRoom.IsValid ? (curRoom.Type?.Name ?? "") : "";

        // 0. Deck Card Selection Screen (Enchant / Upgrade / Transform / Remove / Duplicate modal)
        if (deckSelectScreen.IsValid && !deckSelectScreen.IsNull)
        {
            var selCards = deckSelectScreen.ReadObj("_cards").EnumerateList().Select(c => ParseCard(c, loc)).ToList();
            if (selCards.Count > 0)
            {
                string prompt = "";
                string promptKey = "";
                int minSel = 1, maxSel = 1;
                bool canSkipSel = false;
                try
                {
                    var prefsField = deckSelectScreen.Type?.GetFieldByName("_prefs");
                    if (prefsField is not null && prefsField.IsValueType)
                    {
                        var prefsVal = deckSelectScreen.ReadValueTypeField("_prefs");
                        var promptObj = prefsVal.ReadObjectField("<Prompt>k__BackingField");
                        prompt = loc.FormatLocString(promptObj);
                        string lt = promptObj.ReadStr("<LocTable>k__BackingField");
                        string lk = promptObj.ReadStr("<LocEntryKey>k__BackingField");
                        if (!string.IsNullOrEmpty(lk)) promptKey = string.IsNullOrEmpty(lt) ? lk : $"{lt}/{lk}";
                        try { minSel = prefsVal.ReadField<int>("<MinSelect>k__BackingField"); } catch { }
                        try { maxSel = prefsVal.ReadField<int>("<MaxSelect>k__BackingField"); } catch { }
                        try { canSkipSel = prefsVal.ReadField<bool>("<Cancelable>k__BackingField"); } catch { }
                    }
                    else
                    {
                        var prefsObj = deckSelectScreen.ReadObj("_prefs");
                        var promptObj = prefsObj.ReadObj("<Prompt>k__BackingField");
                        prompt = loc.FormatLocString(promptObj);
                        string lt = promptObj.ReadStr("<LocTable>k__BackingField");
                        string lk = promptObj.ReadStr("<LocEntryKey>k__BackingField");
                        if (!string.IsNullOrEmpty(lk)) promptKey = string.IsNullOrEmpty(lt) ? lk : $"{lt}/{lk}";
                        minSel = prefsObj.ReadInt("<MinSelect>k__BackingField", 1);
                        maxSel = prefsObj.ReadInt("<MaxSelect>k__BackingField", 1);
                        canSkipSel = prefsObj.ReadBool("<Cancelable>k__BackingField", false);
                    }
                }
                catch { }

                string mode = deckSelectMode;
                if (mode == "CHOOSE_CARD")
                {
                    bool allNeg = selCards.All(c =>
                    {
                        string t = (c["type"] as string ?? "").ToUpperInvariant();
                        return t == "STATUS" || t == "CURSE";
                    });
                    if (allNeg) mode = "CHOOSE_DEBUFF";
                }
                else if (mode == "SIMPLE_SELECT")
                {
                    string pLow = prompt.ToLowerInvariant();
                    if (pLow.Contains("加入") || pLow.Contains("add")) mode = "ADD_CARD";
                    else if (pLow.Contains("复制") || pLow.Contains("duplicate") || pLow.Contains("copy")) mode = "DUPLICATE";
                    else if (pLow.Contains("变化") || pLow.Contains("transform")) mode = "TRANSFORM";
                    else if (pLow.Contains("升级") || pLow.Contains("upgrade")) mode = "UPGRADE";
                    else if (pLow.Contains("移除") || pLow.Contains("remove")) mode = "REMOVE";
                    else mode = "ADD_CARD";
                }
                else if (mode == "CARD_SELECT")
                {
                    string pLow = prompt.ToLowerInvariant();
                    if (pLow.Contains("加入") || pLow.Contains("add")) mode = "ADD_CARD";
                    else if (pLow.Contains("复制") || pLow.Contains("duplicate") || pLow.Contains("copy")) mode = "DUPLICATE";
                    else if (pLow.Contains("变化") || pLow.Contains("transform")) mode = "TRANSFORM";
                    else if (pLow.Contains("升级") || pLow.Contains("upgrade")) mode = "UPGRADE";
                    else mode = "REMOVE";
                }

                string enchId = "";
                string enchZh = "";
                int enchAmt = 0;
                if (mode == "ENCHANT")
                {
                    var enchObj = deckSelectScreen.ReadObj("_enchantment");
                    if (enchObj.IsValid && !enchObj.IsNull)
                    {
                        enchId = enchObj.ReadModelEntry();
                        enchZh = loc.LookupTitle("enchantments", enchId);
                        if (string.IsNullOrEmpty(enchZh)) enchZh = enchId;
                    }
                    enchAmt = deckSelectScreen.ReadInt("_enchantmentAmount", 0);
                }

                screenType = "DECK_SELECT";
                screenState = new Dictionary<string, object?>
                {
                    ["mode"] = mode,
                    ["prompt"] = prompt,
                    ["prompt_key"] = promptKey,
                    ["min_select"] = minSel,
                    ["max_select"] = maxSel,
                    ["can_skip"] = canSkipSel,
                    ["enchantment_id"] = enchId,
                    ["enchantment_name"] = enchZh,
                    ["enchantment_amount"] = enchAmt,
                    ["cards"] = selCards
                };
            }
        }

        // 1. Card Reward Selection
        if (screenType == "NONE" && cardRewardScreen.IsValid && !cardRewardScreen.IsNull)
        {
            var opts = new List<Dictionary<string, object?>>();
            var optObj = cardRewardScreen.ReadObj("_options");
            if (optObj.IsValid && !optObj.IsNull)
            {
                IEnumerable<ClrObject> items = optObj.IsArray
                    ? Enumerable.Range(0, optObj.AsArray().Length).Select(i => optObj.AsArray().GetObjectValue(i))
                    : optObj.EnumerateList();
                foreach (var res in items)
                {
                    if (!res.IsValid || res.IsNull) continue;
                    var cardObj = res.ReadObj("_modifiedCard");
                    if (!cardObj.IsValid || cardObj.IsNull) cardObj = res.ReadObj("originalCard");
                    if (cardObj.IsValid && !cardObj.IsNull) opts.Add(ParseCard(cardObj, loc));
                }
            }
            if (opts.Count > 0)
            {
                screenType = "CARD_REWARD";
                screenState = new Dictionary<string, object?> { ["cards"] = opts, ["skip_available"] = true };
            }
        }

        // 1.5. Rewards Screen (when unclaimed potions exceed remaining empty potion slots!)
        if (screenType == "NONE" && rewardsScreen.IsValid && !rewardsScreen.IsNull)
        {
            var rewardPotions = new List<Dictionary<string, object?>>();
            foreach (var btn in rewardsScreen.ReadObj("_rewardButtons").EnumerateList())
            {
                var rew = btn.ReadObj("<Reward>k__BackingField");
                if (!rew.IsValid || rew.IsNull) continue;
                if (!(rew.Type?.Name ?? "").EndsWith("PotionReward", StringComparison.Ordinal)) continue;
                if (rew.ReadBool("_wasTaken", false)) continue;
                var pm = rew.ReadObj("<Potion>k__BackingField");
                string pid = pm.ReadModelEntry();
                if (string.IsNullOrEmpty(pid)) continue;
                rewardPotions.Add(new Dictionary<string, object?>
                {
                    ["id"] = pid,
                    ["name"] = loc.LookupTitle("potions", pid),
                    ["can_use"] = !pid.Contains("FAIRY", StringComparison.OrdinalIgnoreCase),
                    ["vars"] = pm.ReadDynamicVars()
                });
            }
            if (rewardPotions.Count > 0 && (potions.Count + rewardPotions.Count) > maxPotionSlots)
            {
                screenType = "DECK_SELECT";
                screenState = new Dictionary<string, object?>
                {
                    ["mode"] = "POTION_REWARD",
                    ["prompt"] = "药水栏位不足，选择拿取或替换药水",
                    ["max_potion_slots"] = maxPotionSlots,
                    ["potions"] = rewardPotions,
                    ["cards"] = new List<object>()
                };
            }
        }

        // 2. Map Screen
        if (screenType == "NONE" && mapScreen.IsValid && mapScreen.ReadBool("<IsOpen>k__BackingField"))
        {
            screenType = "MAP";
        }

        // 3. Shop Screen
        if (screenType == "NONE" && merchantScreen.IsValid)
        {
            var inv = merchantScreen.ReadObj("<Inventory>k__BackingField");
            if (inv.IsValid && !inv.IsNull)
            {
                screenType = "SHOP_SCREEN";
                var shopCards = new List<Dictionary<string, object?>>();
                foreach (var listField in new[] { "_characterCardEntries", "_colorlessCardEntries" })
                {
                    foreach (var ce in inv.ReadObj(listField).EnumerateList())
                    {
                        var cr = ce.ReadObj("<CreationResult>k__BackingField");
                        var cardObj = cr.ReadObj("_modifiedCard");
                        if (!cardObj.IsValid || cardObj.IsNull) cardObj = cr.ReadObj("originalCard");
                        if (!cardObj.IsValid || cardObj.IsNull) continue;
                        var parsed = ParseCard(cardObj, loc);
                        parsed["price"] = ce.ReadInt("_cost", 75);
                        parsed["on_sale"] = ce.ReadBool("<IsOnSale>k__BackingField", false);
                        parsed["section"] = listField == "_colorlessCardEntries" ? "COLORLESS_CARD" : "CHARACTER_CARD";
                        shopCards.Add(parsed);
                    }
                }
                var shopRelics = inv.ReadObj("_relicEntries").EnumerateList().Select(re =>
                {
                    var m = re.ReadObj("<Model>k__BackingField");
                    string rid = m.ReadModelEntry();
                    return new Dictionary<string, object?>
                    {
                        ["id"] = rid,
                        ["name"] = loc.LookupTitle("relics", rid),
                        ["price"] = re.ReadInt("_cost", 150)
                    };
                }).Where(d => !string.IsNullOrEmpty(d["id"] as string)).ToList();

                var shopPotions = inv.ReadObj("_potionEntries").EnumerateList().Select(pe =>
                {
                    var m = pe.ReadObj("<Model>k__BackingField");
                    string pid = m.ReadModelEntry();
                    return new Dictionary<string, object?>
                    {
                        ["id"] = pid,
                        ["name"] = loc.LookupTitle("potions", pid),
                        ["price"] = pe.ReadInt("_cost", 50)
                    };
                }).Where(d => !string.IsNullOrEmpty(d["id"] as string)).ToList();

                var rem = inv.ReadObj("<CardRemovalEntry>k__BackingField");
                bool purgeAvail = rem.IsValid && !rem.IsNull && !rem.ReadBool("<Used>k__BackingField");
                int purgeCost = rem.IsValid && !rem.IsNull ? rem.ReadInt("_cost", 75) : 75;

                screenState = new Dictionary<string, object?>
                {
                    ["cards"] = shopCards,
                    ["relics"] = shopRelics,
                    ["potions"] = shopPotions,
                    ["purge_available"] = purgeAvail,
                    ["purge_cost"] = purgeCost
                };
            }
        }

        // 4. RestSiteRoom
        if (screenType == "NONE" && (roomTypeName.EndsWith("RestSiteRoom", StringComparison.Ordinal) || restRoomNode.IsValid) && !curRoom.ReadBool("_isPreFinished"))
        {
            var restRoom = roomTypeName.EndsWith("RestSiteRoom", StringComparison.Ordinal) ? curRoom : restRoomNode.ReadObj("_room");
            if (!restRoom.IsValid || restRoom.IsNull) restRoom = curRoom;
            var restOpts = new List<string>();
            var sync = restRoom.ReadObj("_synchronizer");
            foreach (var prs in sync.ReadObj("_restSites").EnumerateList())
            {
                foreach (var ro in prs.ReadObj("options").EnumerateList())
                {
                    string rname = ro.Type?.Name ?? "";
                    if (!string.IsNullOrEmpty(rname))
                        restOpts.Add(rname.Split('.').Last().Replace("RestSiteOption", ""));
                }
            }
            screenType = "REST";
            screenState = new Dictionary<string, object?> { ["rest_options"] = restOpts };
        }

        // 5. EventRoom (with official Chinese localized option titles & descriptions!)
        if (screenType == "NONE" && (roomTypeName.EndsWith("EventRoom", StringComparison.Ordinal) || eventRoomNode.IsValid))
        {
            var evModel = eventRoomNode.IsValid ? eventRoomNode.ReadObj("_event") : default;
            if (!evModel.IsValid || evModel.IsNull)
                evModel = curRoom.ReadObj("<CanonicalEvent>k__BackingField");
            if (evModel.IsValid && !evModel.IsNull && !evModel.ReadBool("_isFinished"))
            {
                screenType = "EVENT";
                string evId = evModel.ReadModelEntry();
                string evTitle = loc.LookupTitle("events", evId);
                if (string.IsNullOrEmpty(evTitle)) evTitle = loc.LookupTitle("ancients", evId);
                var evVars = evModel.ReadDynamicVars();

                var opts = new List<Dictionary<string, object?>>();
                int idx = 0;
                foreach (var eo in evModel.ReadObj("_currentOptions").EnumerateList())
                {
                    string tk = eo.ReadStr("<TextKey>k__BackingField");
                    var relicObj = eo.ReadObj("<Relic>k__BackingField");
                    string relicId = relicObj.ReadModelEntry();
                    string cardId = "";
                    var optVars = new Dictionary<string, double>(evVars, StringComparer.OrdinalIgnoreCase);
                    var optStrVars = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    if (relicObj.IsValid && !relicObj.IsNull)
                    {
                        foreach (var kv in relicObj.ReadDynamicVars()) optVars[kv.Key] = kv.Value;
                        foreach (var kv in relicObj.ReadDynamicStringVars()) optStrVars[kv.Key] = kv.Value;
                        var ancCardObj = relicObj.ReadObj("_ancientCard");
                        if (ancCardObj.IsValid && !ancCardObj.IsNull)
                        {
                            cardId = ancCardObj.ReadModelId();
                            if (!string.IsNullOrEmpty(cardId) && !optStrVars.ContainsKey("AncientCard"))
                            {
                                string cTitle = loc.LookupTitle("cards", cardId);
                                if (!string.IsNullOrEmpty(cTitle)) optStrVars["AncientCard"] = cTitle;
                            }
                        }
                    }
                    bool locked = eo.ReadBool("<IsLocked>k__BackingField");
                    string optTitle = loc.FormatLocString(eo.ReadObj("<Title>k__BackingField"), optVars, optStrVars);
                    string optDesc = loc.FormatLocString(eo.ReadObj("<Description>k__BackingField"), optVars, optStrVars);
                    opts.Add(new Dictionary<string, object?>
                    {
                        ["choice_index"] = idx++,
                        ["text_key"] = tk,
                        ["label"] = optTitle,
                        ["text"] = optDesc,
                        ["relic_id"] = relicId,
                        ["card_id"] = cardId,
                        ["disabled"] = locked
                    });
                }
                screenState = new Dictionary<string, object?>
                {
                    ["event_id"] = evId,
                    ["event_name"] = evTitle,
                    ["options"] = opts
                };
            }
        }

        // 6. CombatRoom
        var combatStateObj = roomTypeName.EndsWith("CombatRoom", StringComparison.Ordinal)
            ? curRoom.ReadObj("<CombatState>k__BackingField")
            : combatTracker.ReadObj("_state");

        if (screenType == "NONE" && roomTypeName.EndsWith("CombatRoom", StringComparison.Ordinal) &&
            combatStateObj.IsValid && !combatStateObj.IsNull && !curRoom.ReadBool("_isPreFinished"))
        {
            var pcs = player.ReadObj("<PlayerCombatState>k__BackingField");
            int energy = pcs.ReadInt("_energy", maxEnergy);
            int stars = pcs.ReadInt("_stars", 0);
            int turn = pcs.ReadInt("<TurnNumber>k__BackingField", 1);
            int roundNum = combatStateObj.ReadInt("<RoundNumber>k__BackingField", turn);
            int pBlock = creature.ReadInt("_block", 0);

            int cardsPlayedThisTurn = 0;
            int attacksPlayedThisTurn = 0;
            int skillsPlayedThisTurn = 0;
            int powersPlayedThisTurn = 0;
            int cardsDrawnThisTurn = 0;
            int energySpentThisTurn = 0;
            int hpLossEventsCombat = 0;
            if (combatManager.IsValid && !combatManager.IsNull)
            {
                var hist = combatManager.ReadObj("<History>k__BackingField");
                foreach (var ent in hist.ReadObj("_entries").EnumerateList())
                {
                    string et = ent.Type?.Name ?? "";
                    int eRound = ent.ReadInt("<RoundNumber>k__BackingField", -1);
                    if (et.EndsWith("CardPlayStartedEntry", StringComparison.Ordinal))
                    {
                        if (eRound != roundNum) continue;
                        var actor = ent.ReadObj("<Actor>k__BackingField");
                        if (actor.IsValid && !actor.IsNull && creature.IsValid && actor.Address != creature.Address) continue;
                        var cp = ent.ReadObj("<CardPlay>k__BackingField");
                        if (cp.IsValid && !cp.IsNull && cp.ReadBool("<IsAutoPlay>k__BackingField")) continue;
                        cardsPlayedThisTurn++;
                        var cardPlayed = cp.ReadObj("<Card>k__BackingField");
                        int cTypeInt = cardPlayed.ReadInt("<Type>k__BackingField", 0);
                        if (cTypeInt == 1) attacksPlayedThisTurn++;
                        else if (cTypeInt == 2) skillsPlayedThisTurn++;
                        else if (cTypeInt == 3) powersPlayedThisTurn++;
                    }
                    else if (et.EndsWith("CardDrawnEntry", StringComparison.Ordinal))
                    {
                        if (eRound != roundNum) continue;
                        var actor = ent.ReadObj("<Actor>k__BackingField");
                        if (actor.IsValid && !actor.IsNull && creature.IsValid && actor.Address != creature.Address) continue;
                        cardsDrawnThisTurn++;
                    }
                    else if (et.EndsWith("EnergySpentEntry", StringComparison.Ordinal))
                    {
                        if (eRound != roundNum) continue;
                        var actor = ent.ReadObj("<Actor>k__BackingField");
                        if (actor.IsValid && !actor.IsNull && creature.IsValid && actor.Address != creature.Address) continue;
                        energySpentThisTurn += ent.ReadInt("<Amount>k__BackingField", 0);
                    }
                    else if (et.EndsWith("DamageReceivedEntry", StringComparison.Ordinal))
                    {
                        var recv = ent.ReadObj("<Receiver>k__BackingField");
                        if (recv.IsValid && !recv.IsNull && creature.IsValid && recv.Address == creature.Address)
                        {
                            var resObj = ent.ReadObj("<Result>k__BackingField");
                            if (resObj.IsValid && !resObj.IsNull && resObj.ReadInt("<UnblockedDamage>k__BackingField", 0) > 0)
                                hpLossEventsCombat++;
                        }
                    }
                }
            }

            int ostyHp = 0;
            int ostyMaxHp = 0;
            foreach (var pet in pcs.ReadObj("_pets").EnumerateList())
            {
                ostyHp += pet.ReadInt("_currentHp", 0);
                ostyMaxHp += pet.ReadInt("_maxHp", 0);
            }

            var pPowers = new Dictionary<string, int>();
            foreach (var pw in creature.ReadObj("_powers").EnumerateList())
            {
                string pid = pw.ReadModelEntry();
                if (!string.IsNullOrEmpty(pid)) pPowers[pid] = pw.ReadInt("_amount", 0);
            }
            int focusAmt = pPowers.TryGetValue("POWER.FOCUS", out int fv) ? fv : 0;

            var hand = pcs.ReadObj("<Hand>k__BackingField").ReadObj("_cards").EnumerateList().Select(c => ParseCard(c, loc)).ToList();
            var drawPile = pcs.ReadObj("<DrawPile>k__BackingField").ReadObj("_cards").EnumerateList().Select(c => ParseCard(c, loc)).ToList();
            var discardPile = pcs.ReadObj("<DiscardPile>k__BackingField").ReadObj("_cards").EnumerateList().Select(c => ParseCard(c, loc)).ToList();
            var exhaustPile = pcs.ReadObj("<ExhaustPile>k__BackingField").ReadObj("_cards").EnumerateList().Select(c => ParseCard(c, loc)).ToList();

            // Defect OrbQueue
            var orbQueueObj = pcs.ReadObj("<OrbQueue>k__BackingField");
            int orbCap = orbQueueObj.ReadInt("<Capacity>k__BackingField", 0);
            var orbsList = new List<Dictionary<string, object?>>();
            foreach (var orb in orbQueueObj.ReadObj("_orbs").EnumerateList())
            {
                string oid = orb.ReadModelEntry();
                if (string.IsNullOrEmpty(oid)) continue;
                int passive = 0, evoke = 0;
                if (oid.Contains("LIGHTNING", StringComparison.OrdinalIgnoreCase))
                {
                    passive = Math.Max(0, 3 + focusAmt);
                    evoke = Math.Max(0, 8 + focusAmt);
                }
                else if (oid.Contains("FROST", StringComparison.OrdinalIgnoreCase))
                {
                    passive = Math.Max(0, 2 + focusAmt);
                    evoke = Math.Max(0, 5 + focusAmt);
                }
                else if (oid.Contains("DARK", StringComparison.OrdinalIgnoreCase))
                {
                    passive = Math.Max(0, 6 + focusAmt);
                    evoke = passive;
                    try { evoke = (int)orb.ReadField<decimal>("_evokeVal"); } catch { }
                }
                else if (oid.Contains("PLASMA", StringComparison.OrdinalIgnoreCase))
                {
                    passive = 1;
                    evoke = 2;
                }
                else if (oid.Contains("GLASS", StringComparison.OrdinalIgnoreCase))
                {
                    passive = Math.Max(0, 4 + focusAmt);
                    try { passive = Math.Max(0, (int)orb.ReadField<decimal>("_passiveVal") + focusAmt); } catch { }
                    evoke = passive * 2;
                }
                orbsList.Add(new Dictionary<string, object?>
                {
                    ["id"] = oid,
                    ["passive"] = passive,
                    ["evoke"] = evoke
                });
            }

            // Fool Arrows
            var arrowsList = new List<int>();
            foreach (var arrSlot in pcs.ReadObj("_arrows").EnumerateList())
                arrowsList.Add(arrSlot.ReadInt("_status", 0));

            var enemies = new List<Dictionary<string, object?>>();
            foreach (var en in combatStateObj.ReadObj("_enemies").EnumerateList())
            {
                int eHp = en.ReadInt("_currentHp", 0);
                int eMax = en.ReadInt("_maxHp", 1);
                int eBlk = en.ReadInt("_block", 0);
                var mon = en.ReadObj("<Monster>k__BackingField");
                string mId = mon.ReadModelEntry();
                string mName = loc.LookupTitle("monsters", mId);
                var mPowers = new Dictionary<string, int>();
                foreach (var pw in en.ReadObj("_powers").EnumerateList())
                {
                    string pid = pw.ReadModelEntry();
                    if (!string.IsNullOrEmpty(pid)) mPowers[pid] = pw.ReadInt("_amount", 0);
                }

                int moveDmg = 0;
                int moveHits = 1;
                var intentTags = new List<string>();
                var intentStructs = new List<Dictionary<string, object?>>();
                var nextMove = mon.ReadObj("<NextMove>k__BackingField");
                if (nextMove.IsValid && !nextMove.IsNull)
                {
                    var intents = nextMove.ReadObj("<Intents>k__BackingField");
                    IEnumerable<ClrObject> intentItems = intents.IsArray
                        ? Enumerable.Range(0, intents.AsArray().Length).Select(i => intents.AsArray().GetObjectValue(i))
                        : intents.EnumerateList();
                    foreach (var it in intentItems)
                    {
                        if (!it.IsValid || it.IsNull) continue;
                        string itName = it.Type?.Name ?? "";
                        if (itName.Contains("AttackIntent", StringComparison.Ordinal) || itName.Contains("DeathBlowIntent", StringComparison.Ordinal))
                        {
                            if (!intentTags.Contains("ATTACK")) intentTags.Add("ATTACK");
                            int rep = Math.Max(1, it.ReadInt("_repeat", 1));
                            if (rep > 1) moveHits = Math.Max(moveHits, rep);

                            int foundDmg = 0;
                            var dmgCalc = it.ReadObj("<DamageCalc>k__BackingField");
                            var targetObj = dmgCalc.ReadObj("_target");
                            if (targetObj.IsValid && !targetObj.IsNull && targetObj.Type is not null)
                            {
                                foreach (var cf in targetObj.Type.Fields)
                                {
                                    if (cf.Name is null) continue;
                                    if (cf.ElementType == ClrElementType.Int32)
                                    {
                                        int v = targetObj.ReadInt(cf.Name, 0);
                                        if (v > 0 && v < 300) foundDmg = Math.Max(foundDmg, v);
                                    }
                                    else if (cf.Type?.Name == "System.Decimal")
                                    {
                                        try
                                        {
                                            int v = (int)targetObj.ReadField<decimal>(cf.Name);
                                            if (v > 0 && v < 300) foundDmg = Math.Max(foundDmg, v);
                                        }
                                        catch { }
                                    }
                                }
                            }
                            if (foundDmg == 0)
                            {
                                var mVars = mon.ReadDynamicVars();
                                if (mVars.TryGetValue("Damage", out double dVal) || mVars.TryGetValue("AttackDamage", out dVal))
                                    foundDmg = Math.Max(foundDmg, (int)dVal);
                            }
                            moveDmg = Math.Max(moveDmg, foundDmg);
                            string atkType = itName.Contains("DeathBlow", StringComparison.Ordinal)
                                ? "DeathBlow"
                                : (rep > 1 ? "MultiAttack" : "SingleAttack");
                            intentStructs.Add(new Dictionary<string, object?>
                            {
                                ["type"] = atkType,
                                ["damage"] = foundDmg,
                                ["hits"] = rep,
                                ["card_count"] = 0
                            });
                        }
                        else if (itName.Contains("BuffIntent", StringComparison.Ordinal))
                        {
                            intentTags.Add("BUFF");
                            intentStructs.Add(new Dictionary<string, object?> { ["type"] = "Buff", ["damage"] = 0, ["hits"] = 0, ["card_count"] = 0 });
                        }
                        else if (itName.Contains("CardDebuffIntent", StringComparison.Ordinal) || itName.Contains("StatusIntent", StringComparison.Ordinal))
                        {
                            intentTags.Add("STATUS");
                            int cc = Math.Max(1, it.ReadInt("<CardCount>k__BackingField", it.ReadInt("_cardCount", 1)));
                            intentStructs.Add(new Dictionary<string, object?> { ["type"] = "Status", ["damage"] = 0, ["hits"] = 0, ["card_count"] = cc });
                        }
                        else if (itName.Contains("DebuffIntent", StringComparison.Ordinal))
                        {
                            intentTags.Add("DEBUFF");
                            string dt = itName.Contains("Strong", StringComparison.Ordinal) ? "DebuffStrong" : "Debuff";
                            intentStructs.Add(new Dictionary<string, object?> { ["type"] = dt, ["damage"] = 0, ["hits"] = 0, ["card_count"] = 0 });
                        }
                        else if (itName.Contains("DefendIntent", StringComparison.Ordinal))
                        {
                            intentTags.Add("DEFEND");
                            intentStructs.Add(new Dictionary<string, object?> { ["type"] = "Defend", ["damage"] = 0, ["hits"] = 0, ["card_count"] = 0 });
                        }
                        else if (itName.Contains("HealIntent", StringComparison.Ordinal))
                        {
                            intentTags.Add("HEAL");
                            intentStructs.Add(new Dictionary<string, object?> { ["type"] = "Heal", ["damage"] = 0, ["hits"] = 0, ["card_count"] = 0 });
                        }
                        else if (itName.Contains("SummonIntent", StringComparison.Ordinal))
                        {
                            intentTags.Add("SUMMON");
                            intentStructs.Add(new Dictionary<string, object?> { ["type"] = "Summon", ["damage"] = 0, ["hits"] = 0, ["card_count"] = 0 });
                        }
                        else if (itName.Contains("SleepIntent", StringComparison.Ordinal))
                        {
                            intentTags.Add("SLEEP");
                            intentStructs.Add(new Dictionary<string, object?> { ["type"] = "Sleep", ["damage"] = 0, ["hits"] = 0, ["card_count"] = 0 });
                        }
                        else if (itName.Contains("StunIntent", StringComparison.Ordinal))
                        {
                            intentTags.Add("STUN");
                            intentStructs.Add(new Dictionary<string, object?> { ["type"] = "Stun", ["damage"] = 0, ["hits"] = 0, ["card_count"] = 0 });
                        }
                        else if (itName.Contains("EscapeIntent", StringComparison.Ordinal))
                        {
                            intentTags.Add("ESCAPE");
                            intentStructs.Add(new Dictionary<string, object?> { ["type"] = "Escape", ["damage"] = 0, ["hits"] = 0, ["card_count"] = 0 });
                        }
                    }
                }
                string intentStr = intentTags.Count > 0 ? string.Join("+", intentTags.Distinct()) : "UNKNOWN";

                enemies.Add(new Dictionary<string, object?>
                {
                    ["id"] = mId,
                    ["name"] = mName,
                    ["slot"] = en.ReadStr("<SlotName>k__BackingField"),
                    ["current_hp"] = eHp,
                    ["max_hp"] = eMax,
                    ["block"] = eBlk,
                    ["intent"] = intentStr,
                    ["intents"] = intentStructs,
                    ["move_base_damage"] = moveDmg,
                    ["move_hits"] = moveHits,
                    ["is_gone"] = eHp <= 0,
                    ["powers"] = mPowers
                });
            }

            if (enemies.Any(e => (int)(e["current_hp"] ?? 0) > 0))
            {
                screenType = "COMBAT";
                combatData = new Dictionary<string, object?>
                {
                    ["turn"] = turn,
                    ["round_number"] = roundNum,
                    ["player"] = new Dictionary<string, object?>
                    {
                        ["energy"] = energy,
                        ["max_energy"] = maxEnergy,
                        ["stars"] = stars,
                        ["osty_hp"] = ostyHp,
                        ["osty_max_hp"] = ostyMaxHp,
                        ["orb_capacity"] = orbCap,
                        ["orbs"] = orbsList,
                        ["arrows"] = arrowsList,
                        ["block"] = pBlock,
                        ["cards_played_this_turn"] = cardsPlayedThisTurn,
                        ["attacks_played_this_turn"] = attacksPlayedThisTurn,
                        ["skills_played_this_turn"] = skillsPlayedThisTurn,
                        ["powers_played_this_turn"] = powersPlayedThisTurn,
                        ["cards_drawn_this_turn"] = cardsDrawnThisTurn,
                        ["energy_spent_this_turn"] = energySpentThisTurn,
                        ["hp_loss_events_combat"] = hpLossEventsCombat,
                        ["powers"] = pPowers
                    },
                    ["hand"] = hand,
                    ["draw_pile"] = drawPile,
                    ["discard_pile"] = discardPile,
                    ["exhaust_pile"] = exhaustPile,
                    ["monsters"] = enemies
                };
            }
        }

        var visitedNodesList = new List<Dictionary<string, int>>();
        // Read live ActMap DAG and visited coordinates directly from RunState (works in Solo + Co-op Host/Client!)
        var mapNodesList = new List<Dictionary<string, object?>>();
        Dictionary<string, int>? currentNodeDict = null;
        var nextNodesList = new List<Dictionary<string, int>>();
        try
        {
            var actMap = runState.ReadObj("<Map>k__BackingField");
            if (actMap.IsValid && !actMap.IsNull)
            {
                var visitedMap = new Dictionary<ulong, ClrObject>();
                var q = new Queue<ClrObject>();
                void EnqueuePt(ClrObject pt)
                {
                    if (pt.IsValid && !pt.IsNull && visitedMap.TryAdd(pt.Address, pt))
                        q.Enqueue(pt);
                }
                EnqueuePt(actMap.ReadObj("<StartingMapPoint>k__BackingField"));
                foreach (var sp in actMap.ReadObj("startMapPoints").EnumerateObjHashSet())
                    EnqueuePt(sp);
                EnqueuePt(actMap.ReadObj("<BossMapPoint>k__BackingField"));

                var childrenByCoord = new Dictionary<(int, int), List<(int, int)>>();
                while (q.Count > 0)
                {
                    var pt = q.Dequeue();
                    int col = 0, row = 0;
                    try
                    {
                        var cv = pt.ReadValueTypeField("coord");
                        col = cv.ReadField<int>("col");
                        row = cv.ReadField<int>("row");
                    }
                    catch { continue; }

                    int ptype = pt.ReadInt("<PointType>k__BackingField", 5);
                    string sym = ptype switch
                    {
                        1 => "?",
                        2 => "$",
                        3 => "T",
                        4 => "R",
                        5 => "M",
                        6 => "E",
                        7 => "B",
                        8 => "A",
                        _ => "M"
                    };

                    var childDicts = new List<Dictionary<string, int>>();
                    var childCoords = new List<(int, int)>();
                    foreach (var ch in pt.ReadObj("<Children>k__BackingField").EnumerateObjHashSet())
                    {
                        EnqueuePt(ch);
                        try
                        {
                            var ccv = ch.ReadValueTypeField("coord");
                            int cc = ccv.ReadField<int>("col");
                            int cr = ccv.ReadField<int>("row");
                            childDicts.Add(new Dictionary<string, int> { ["x"] = cc, ["y"] = cr });
                            childCoords.Add((cc, cr));
                        }
                        catch { }
                    }
                    childrenByCoord[(col, row)] = childCoords;
                    mapNodesList.Add(new Dictionary<string, object?>
                    {
                        ["x"] = col,
                        ["y"] = row,
                        ["symbol"] = sym,
                        ["children"] = childDicts
                    });
                }

                // Read RunState._visitedMapCoords (List<MapCoord>) for exact current position
                var visListObj = runState.ReadObj("_visitedMapCoords");
                if (visListObj.IsValid && !visListObj.IsNull)
                {
                    var items = visListObj.ReadObj("_items");
                    int size = visListObj.ReadInt("_size", 0);
                    if (items.IsValid && !items.IsNull && items.IsArray && size > 0)
                    {
                        var arr = items.AsArray();
                        int limVis = Math.Min(size, arr.Length);
                        for (int vi = 0; vi < limVis; vi++)
                        {
                            try
                            {
                                var vc = arr.GetStructValue(vi);
                                visitedNodesList.Add(new Dictionary<string, int>
                                {
                                    ["x"] = vc.ReadField<int>("col"),
                                    ["y"] = vc.ReadField<int>("row")
                                });
                            }
                            catch { }
                        }
                        int lastIdx = Math.Min(size - 1, arr.Length - 1);
                        var lastCoord = arr.GetStructValue(lastIdx);
                        int curX = lastCoord.ReadField<int>("col");
                        int curY = lastCoord.ReadField<int>("row");
                        currentNodeDict = new Dictionary<string, int> { ["x"] = curX, ["y"] = curY };
                        if (childrenByCoord.TryGetValue((curX, curY), out var nexts))
                        {
                            foreach (var (nx, ny) in nexts)
                                nextNodesList.Add(new Dictionary<string, int> { ["x"] = nx, ["y"] = ny });
                        }
                    }
                }
                if (currentNodeDict is null && nextNodesList.Count == 0)
                {
                    foreach (var sp in actMap.ReadObj("startMapPoints").EnumerateObjHashSet())
                    {
                        try
                        {
                            var scv = sp.ReadValueTypeField("coord");
                            nextNodesList.Add(new Dictionary<string, int>
                            {
                                ["x"] = scv.ReadField<int>("col"),
                                ["y"] = scv.ReadField<int>("row")
                            });
                        }
                        catch { }
                    }
                }
            }
        }
        catch { }

        return new Dictionary<string, object?>
        {
            ["in_game"] = true,
            ["source"] = "ClrMD",
            ["game_state"] = new Dictionary<string, object?>
            {
                ["class"] = charId,
                ["ascension_level"] = asc,
                ["game_mode"] = gameModeInt,
                ["act"] = actIdx + 1,
                ["act_id"] = actId,
                ["boss_encounter"] = bossEncounter,
                ["second_boss_encounter"] = secondBossEncounter,
                ["ancient_event"] = ancientEvent,
                ["normal_visited"] = normalVisited,
                ["elite_visited"] = eliteVisited,
                ["boss_visited"] = bossVisited,
                ["floor"] = actFloor,
                ["current_hp"] = curHp,
                ["max_hp"] = maxHp,
                ["gold"] = gold,
                ["max_energy"] = maxEnergy,
                ["max_potion_slots"] = maxPotionSlots,
                ["screen_type"] = screenType,
                ["room_type"] = roomTypeName,
                ["deck"] = deck,
                ["relics"] = relics,
                ["potions"] = potions,
                ["map"] = mapNodesList,
                ["visited_nodes"] = visitedNodesList,
                ["current_node"] = currentNodeDict,
                ["next_nodes"] = nextNodesList,
                ["combat_state"] = combatData,
                ["screen_state"] = screenState
            }
        };
    }

    public static void Main(string[] args)
    {
        bool daemon = args.Contains("--daemon");
        DataTarget? target = null;
        ClrRuntime? runtime = null;
        LocCache loc = new();
        int attachedPid = -1;

        void Detach()
        {
            runtime?.Dispose();
            target?.Dispose();
            runtime = null;
            target = null;
            loc = new();
            attachedPid = -1;
        }

        string PollOnce()
        {
            var procs = Process.GetProcessesByName("SlayTheSpire2");
            if (procs.Length == 0)
            {
                Detach();
                return JsonSerializer.Serialize(new { in_game = false, reason = "not_running" });
            }

            var proc = procs[0];
            if (proc.Id != attachedPid || runtime is null)
            {
                Detach();
                string gameDir = Path.GetDirectoryName(proc.MainModule!.FileName)!;
                string dacPath = Path.Combine(gameDir, "data_sts2_windows_x86_64", "mscordaccore.dll");
                target = DataTarget.AttachToProcess(proc.Id, suspend: false);
                var clrInfo = target.ClrVersions[0];
                runtime = File.Exists(dacPath) ? clrInfo.CreateRuntime(dacPath) : clrInfo.CreateRuntime();
                attachedPid = proc.Id;
            }
            else
            {
                target?.DataReader.FlushCachedData();
                runtime.FlushCachedData();
            }

            var snap = CaptureSnapshot(runtime.Heap, loc);
            return JsonSerializer.Serialize(snap);
        }

        if (!daemon)
        {
            try { Console.WriteLine(PollOnce()); }
            catch (Exception ex) { Console.WriteLine(JsonSerializer.Serialize(new { in_game = false, error = ex.Message })); }
            finally { Detach(); }
            return;
        }

        while (true)
        {
            string? line = Console.ReadLine();
            if (line is null || line.Trim() == "__EXIT__") break;
            try
            {
                Console.WriteLine(PollOnce());
            }
            catch
            {
                Detach();
                try { Console.WriteLine(PollOnce()); }
                catch (Exception ex2)
                {
                    Console.WriteLine(JsonSerializer.Serialize(new { in_game = false, error = ex2.Message }));
                }
            }
            Console.Out.Flush();
        }
        Detach();
    }
}
