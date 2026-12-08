using System.ServiceModel;

namespace Calc.Web.Services
{
    public class StatusService : IStatus
    {
        public string Ping()
        {
            return "pong";
        }
    }
}
