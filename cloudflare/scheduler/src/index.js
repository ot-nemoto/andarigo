// Worker の入口（#325）。入口のファイルの名前付きの export は Worker の handler として扱われるので、処理は scheduler.js に置く
import { run } from "./scheduler.js";

export default {
  async scheduled(controller, env) {
    await run(env, new Date(controller.scheduledTime), controller.cron);
  },
};
