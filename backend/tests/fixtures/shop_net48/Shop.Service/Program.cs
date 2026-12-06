using System.ServiceProcess;

namespace Shop.Service
{
    static class Program
    {
        static void Main()
        {
            ServiceBase.Run(new ServiceBase[] { new NightlyService() });
        }
    }
}
