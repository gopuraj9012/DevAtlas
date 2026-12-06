using System.ServiceProcess;
using System.Threading;

namespace Shop.Service
{
    public class NightlyService : ServiceBase
    {
        private Timer _timer;

        protected override void OnStart(string[] args)
        {
            _timer = new Timer(_ => new Shop.Core.OrderService().Find(1), null, 0, 60000);
        }

        protected override void OnStop()
        {
            _timer?.Dispose();
        }
    }
}
