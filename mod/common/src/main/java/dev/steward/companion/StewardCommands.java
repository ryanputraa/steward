package dev.steward.companion;

import com.mojang.brigadier.CommandDispatcher;
import com.mojang.brigadier.arguments.StringArgumentType;
import com.mojang.brigadier.builder.LiteralArgumentBuilder;
import com.mojang.brigadier.context.CommandContext;
import com.mojang.brigadier.suggestion.SuggestionProvider;
import dev.steward.companion.core.Log;
import dev.steward.companion.core.RequestWriter;
import dev.steward.companion.core.RequestWriter.Requester;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.commands.SharedSuggestionProvider;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerPlayer;

import java.util.List;

/**
 * /claude, the same tree as the KubeJS script it replaces:
 * <pre>
 *   /claude &lt;message&gt;                  ask privately: only you see the answer
 *   /claude [help] | status | stop | forget help, what it's doing, stop or reset your private chat
 *   /claude persona &lt;name&gt;             switch Claude's character (ops)
 *   /claude listen on|off                turn the "Claude ..." chat wake word on or off (ops)
 *   /claude guard [off|soft|hard]        cheat guard (ops)
 * </pre>
 * Each one only drops a request file in steward/inbox; the Steward bridge checks the player against ops.json and
 * answers in chat, so there is no feedback here unless the file couldn't be written.
 *
 * <p>/steward ping (ops and console, so RCON works) answers "steward companion &lt;version&gt;" so Steward can
 * tell the mod is installed.
 */
final class StewardCommands {

    private static final int OPS = 2;

    /** Personas Steward ships with; only suggestions, any word is accepted. */
    private static final List<String> KNOWN_PERSONAS = List.of("plain", "butler", "ringmaster", "big_sis");

    private static final SuggestionProvider<CommandSourceStack> PERSONA_SUGGESTIONS =
            (ctx, builder) -> SharedSuggestionProvider.suggest(KNOWN_PERSONAS, builder);

    private StewardCommands() {
    }

    static void register(CommandDispatcher<CommandSourceStack> dispatcher) {
        LiteralArgumentBuilder<CommandSourceStack> claude = Commands.literal("claude")
                .executes(ctx -> request(ctx, RequestWriter.HELP, ""))
                .then(Commands.literal("help").executes(ctx -> request(ctx, RequestWriter.HELP, "")))
                .then(Commands.literal("status").executes(ctx -> request(ctx, RequestWriter.STATUS, "")))
                .then(Commands.literal("stop").executes(ctx -> request(ctx, RequestWriter.STOP, "")))
                .then(Commands.literal("forget").executes(ctx -> request(ctx, RequestWriter.FORGET, "")))
                .then(Commands.literal("listen").requires(StewardCommands::isOp)
                        .then(Commands.literal("on").executes(ctx -> request(ctx, RequestWriter.LISTEN, "on")))
                        .then(Commands.literal("off").executes(ctx -> request(ctx, RequestWriter.LISTEN, "off"))))
                .then(Commands.literal("persona").requires(StewardCommands::isOp)
                        .then(Commands.argument("name", StringArgumentType.word())
                                .suggests(PERSONA_SUGGESTIONS)
                                .executes(ctx -> request(ctx, RequestWriter.PERSONA,
                                        StringArgumentType.getString(ctx, "name")))))
                .then(Commands.literal("guard").requires(StewardCommands::isOp)
                        .executes(ctx -> request(ctx, RequestWriter.GUARD, ""))
                        .then(Commands.literal("off").executes(ctx -> request(ctx, RequestWriter.GUARD, "off")))
                        .then(Commands.literal("soft").executes(ctx -> request(ctx, RequestWriter.GUARD, "soft")))
                        .then(Commands.literal("hard").executes(ctx -> request(ctx, RequestWriter.GUARD, "hard"))))
                .then(Commands.argument("message", StringArgumentType.greedyString())
                        .executes(ctx -> request(ctx, RequestWriter.ASK,
                                StringArgumentType.getString(ctx, "message"))));
        dispatcher.register(claude);

        dispatcher.register(Commands.literal("steward").requires(StewardCommands::isOp)
                .then(Commands.literal("ping").executes(StewardCommands::ping)));
    }

    private static boolean isOp(CommandSourceStack source) {
        try {
            return source.hasPermission(OPS);
        } catch (Throwable t) {
            return false;
        }
    }

    private static int request(CommandContext<CommandSourceStack> ctx, String kind, String value) {
        CommandSourceStack source = ctx.getSource();
        try {
            StewardCompanion.requests().write(kind, value, requester(source));
            return 1;
        } catch (Throwable t) {
            Log.error("/claude " + kind + ": could not write the request", t);
            try {
                source.sendFailure(Component.literal("Steward couldn't take that request; see the server log."));
            } catch (Throwable ignored) {
            }
            return 0;
        }
    }

    /** The player who ran the command; anything else (console, RCON, command block) is "console". */
    private static Requester requester(CommandSourceStack source) {
        ServerPlayer player = source.getPlayer();
        if (player == null) return Requester.CONSOLE;
        return new Requester(player.getGameProfile().getName(), player.getUUID().toString());
    }

    private static int ping(CommandContext<CommandSourceStack> ctx) {
        try {
            String reply = "steward companion " + StewardCompanion.version();
            ctx.getSource().sendSuccess(() -> Component.literal(reply), false);
            return 1;
        } catch (Throwable t) {
            Log.error("/steward ping failed", t);
            return 0;
        }
    }
}
